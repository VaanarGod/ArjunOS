"""Semantic search wiring: picks an installed local embedding model, hands it to the memory store and both vault indexes,
and keeps their vectors up to date in the background.

  * off by default; "auto" switches it on with the chosen model (or the best installed one when none is chosen);
  * only models on engines on THIS Mac (loopback) are ever used, and only models that are already installed: nothing is downloaded;
  * saving a memory or indexing a note never waits for the model: a background pass embeds what is new, a little at a time;
  * with no usable model everything keeps working on keyword (BM25/FTS) ranking, and the status says why.
"""
from __future__ import annotations
import asyncio, contextlib, time
from typing import Awaitable, Callable
from ..inference.embeddings import Embedder, EmbeddingError, is_embedding_model, pick_model
from ..security.netguard import NetPolicy, is_loopback_url

PASS_SECONDS = 8.0          # most time one background pass spends embedding (per index)
IDLE_SECONDS = 20.0         # pause between passes
RECHECK_SECONDS = 60.0      # how often a missing model is looked for again
OFFER = "ollama.nomic-embed-text"   # the download the app offers when no embedding model is installed (downloads/catalog.py)


class SemanticSearch:
    def __init__(self, settings, candidates: Callable[[], Awaitable[list]], memory, indexes: Callable[[], list], *,
                 policy: NetPolicy = NetPolicy(), transport=None, clock=time.monotonic):
        """candidates(): [{"ref", "id", "size", "embeddings", "kind", "base_url", "key"}] for every installed model on a usable endpoint."""
        self.settings, self._candidates, self.memory, self._indexes = settings, candidates, memory, indexes
        self._policy, self._transport, self._clock = policy, transport, clock
        self.embedder: Embedder | None = None
        self.state, self.detail = "off", "Semantic search is off."
        self.auto_picked = False
        self._task: asyncio.Task | None = None
        self._last_check = 0.0
        self._wake = asyncio.Event()
        self.last_pass: dict = {}

    # ------------------------------------------------------------ choosing a model
    async def models(self) -> list:
        """Installed embedding models on this Mac, best first (the first one is what "automatic" picks)."""
        try: rows = await self._candidates()
        except Exception: return []
        local = [m for m in rows if is_loopback_url(m.get("base_url", "")) and m.get("kind") in ("ollama", "openai_compat")
                 and is_embedding_model(m["id"], m.get("embeddings"))]
        best = pick_model(local)
        return sorted(local, key=lambda m: (m is not best, m["ref"]))

    def _apply(self, emb: Embedder | None) -> None:
        old, self.embedder = self.embedder, emb
        ref = emb.ref if emb else None
        self.memory.set_embedder(emb, ref, inline=False)
        for ix in self._indexes():
            try: ix.set_embedder(emb, ref)
            except Exception: pass
        if old is not None and old is not emb: old.close()

    async def configure(self) -> dict:
        """Apply the current settings. Safe to call often (it keeps the same embedder when nothing changed)."""
        cfg = self.settings.value
        self._last_check = self._clock()
        if cfg.semantic_search == "off":
            if self.embedder is not None: self._apply(None)
            self.state, self.detail = "off", "Semantic search is off."
            return self.status()
        models = await self.models()
        want = cfg.embedding_model.strip()
        chosen = next((m for m in models if m["ref"] == want), None) if want else (models[0] if models else None)
        self.auto_picked = not want
        if chosen is None:
            if self.embedder is not None: self._apply(None)
            if want: self.state, self.detail = "model_missing", "The chosen embedding model isn't available right now. Search uses keywords until it is."
            else: self.state, self.detail = "no_model", ("No embedding model is installed on this Mac. You can download a small one "
                                                        "(Nomic Embed Text, about 270 MB) through Ollama. Search uses keywords meanwhile.")
            return self.status()
        if self.embedder is not None and self.embedder.ref == chosen["ref"]:
            self.state = "on"; return self.status()
        try:
            emb = Embedder(chosen["base_url"], chosen["id"], kind=chosen["kind"], endpoint_key=chosen["key"], policy=self._policy, transport=self._transport)
        except EmbeddingError as e:
            self._apply(None); self.state, self.detail = "error", str(e); return self.status()
        self._apply(emb)
        self.state, self.detail = "on", f"Using {chosen['id']}" + (" (chosen automatically)" if self.auto_picked else "") + "."
        self._wake.set()
        return self.status()

    # ------------------------------------------------------------ background embedding
    def pass_once(self) -> dict:
        """One time-boxed pass over everything that still needs a vector (runs in a worker thread)."""
        out = {"memory": 0, "indexes": 0}
        if self.embedder is None: return out
        t0 = time.monotonic()
        while time.monotonic() - t0 < PASS_SECONDS:
            n = self.memory.embed_pending(32)
            out["memory"] += n
            if n == 0: break
        for ix in self._indexes():
            try: out["indexes"] += ix.embed_pending(max_seconds=PASS_SECONDS).get("embedded", 0)
            except Exception: pass
        self.last_pass = {**out, "at": time.time()}
        return out

    async def _loop(self):
        while True:
            try:
                if self._clock() - self._last_check >= RECHECK_SECONDS: await self.configure()
                if self.embedder is not None and self.embedder.available:
                    done = await asyncio.to_thread(self.pass_once)
                    if done["memory"] or done["indexes"]: continue           # more to do: keep going
            except asyncio.CancelledError: raise
            except Exception: pass                                           # never let a bad pass end the worker
            self._wake.clear()
            try: await asyncio.wait_for(self._wake.wait(), IDLE_SECONDS)
            except asyncio.TimeoutError: pass

    def start(self):
        if self._task is None: self._task = asyncio.get_running_loop().create_task(self._loop())

    def kick(self):
        self._wake.set()

    async def stop(self):
        if self._task: self._task.cancel()
        with contextlib.suppress(BaseException):
            if self._task: await self._task
        self._task = None
        if self.embedder is not None: self.embedder.close()

    def reindex(self) -> dict:
        """Throw away every vector and embed everything again (e.g. after the engine updated the model)."""
        ref = self.embedder.ref if self.embedder else None
        with self.memory._lock:
            self.memory._db.execute("UPDATE memories SET embedding_status='stale' WHERE embedding_status IN ('embedded','failed')"); self.memory._db.commit()
        for ix in self._indexes():
            with ix._lock:
                ix._db.execute("DELETE FROM vecs"); ix._db.commit(); ix._vcache = None
        self.kick()
        return {"model": ref, **self.status()}

    def status(self) -> dict:
        idx = {}
        for name, ix in zip(("knowledge", "obsidian"), self._indexes()):
            try: idx[name] = ix.vector_stats()
            except Exception: idx[name] = None
        e = self.embedder
        offer = OFFER if self.state == "no_model" else None                  # the app may offer to download one (with consent)
        return {"mode": self.settings.value.semantic_search, "state": self.state, "detail": self.detail, "offer": offer, "chosen": self.settings.value.embedding_model,
                "model": e.ref if e else None, "model_name": e.model if e else None, "auto_picked": self.auto_picked if e else False,
                "available": bool(e and e.available), "dims": e.stats.dims if e else None,
                "last_error": e.stats.last_error if e else None, "memory": self.memory.embedding_stats(), "indexes": idx,
                "last_pass": self.last_pass or None}
