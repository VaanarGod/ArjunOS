"""Local text embeddings for semantic search (memory + knowledge base + Obsidian vault).

Rules:
  * LOOPBACK ONLY: an embedder is only ever built for an engine on this Mac (nothing a user saves or a note contains leaves the machine);
  * only models that are already installed are used (this module never pulls weights);
  * vectors are L2-normalised once, so cosine similarity is a plain dot product everywhere else;
  * failures never break search: a query that cannot be embedded returns None and the caller falls back to keyword ranking.
    After a failure the embedder backs off for a while (a cold model load or a stopped engine must not stall every chat turn).

Engines (tried in this order for Ollama):
  * Ollama  POST /api/embed        {"model", "input": [..]}  -> {"embeddings": [[..], ..]}          (Ollama >= 0.3)
  * Ollama  POST /api/embeddings   {"model", "prompt": ".."} -> {"embedding": [..]}                 (older Ollama)
  * OpenAI-compatible (LM Studio, llama.cpp server, ...)  POST {base}/embeddings {"model", "input": [..]} -> {"data": [{"embedding": [..]}]}
"""
from __future__ import annotations
import math, operator, re, threading, time
from collections import OrderedDict
from dataclasses import dataclass
import httpx
from ..security.netguard import NetPolicy, validate_endpoint, is_loopback_url, EndpointRejected

MAX_INPUT_CHARS = 6000           # one chunk/memory; longer text is cut (engines also truncate, but sending megabytes is wasteful)
BATCH = 16                       # texts per request
QUERY_CACHE = 256

# Known embedding families, best first. A model whose engine says it embeds (capabilities.embeddings) also qualifies.
EMBED_NAME = re.compile(r"(embed|bge-|bge:|nomic|e5-|e5:|minilm|gte-|arctic-embed|mxbai)", re.I)
PREFERENCE = ("nomic-embed", "mxbai-embed", "bge-m3", "bge-", "snowflake-arctic-embed", "e5-", "gte-", "minilm", "embed")


class EmbeddingError(Exception):
    pass


def normalise(v) -> list:
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v] if n else []


def dot(a, b) -> float:
    if not a or not b or len(a) != len(b): return 0.0
    return sum(map(operator.mul, a, b))


def is_embedding_model(model_id: str, caps_embeddings: bool | None = None) -> bool:
    if caps_embeddings is True: return True
    return bool(EMBED_NAME.search(model_id or ""))


def pick_model(models: list) -> dict | None:
    """models: [{"ref": "endpoint|model", "id": .., "size": bytes|None, "embeddings": bool|None}]. The preferred family wins, then the smallest."""
    ok = [m for m in models if is_embedding_model(m["id"], m.get("embeddings"))]
    if not ok: return None
    def rank(m):
        low = m["id"].lower()
        pref = next((i for i, p in enumerate(PREFERENCE) if p in low), len(PREFERENCE))
        return (pref, m.get("size") or 1 << 62, m["id"])
    return sorted(ok, key=rank)[0]


@dataclass
class EmbedStats:
    requests: int = 0
    texts: int = 0
    failures: int = 0
    last_error: str | None = None
    dims: int | None = None


class Embedder:
    """A synchronous embedding client (the memory store and the vault index are synchronous and run in worker threads)."""

    def __init__(self, base_url: str, model: str, *, kind: str = "ollama", endpoint_key: str = "", policy: NetPolicy = NetPolicy(),
                 transport: httpx.BaseTransport | None = None, timeout: float = 120.0, query_timeout: float = 4.0,
                 backoff_seconds: float = 30.0, keep_alive: str = "30m", clock=time.monotonic, require_loopback: bool = True):
        if kind not in ("ollama", "openai_compat"): raise EmbeddingError(f"unsupported engine kind {kind!r}")
        try: url = validate_endpoint(base_url, policy)
        except EndpointRejected as e: raise EmbeddingError(str(e)) from e
        if require_loopback and not is_loopback_url(url):
            raise EmbeddingError("semantic search only uses an embedding model running on this Mac")
        self.base_url, self.model, self.kind = url, model, kind
        self.ref = f"{endpoint_key}|{model}" if endpoint_key else model
        self._c = httpx.Client(base_url=url, follow_redirects=False, timeout=httpx.Timeout(timeout, connect=3.0), transport=transport)
        self._qt, self._backoff, self._keep = query_timeout, backoff_seconds, keep_alive
        self._clock = clock
        self._down_until = 0.0
        self._legacy = False                       # this Ollama only knows /api/embeddings
        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self.stats = EmbedStats()

    def close(self):
        try: self._c.close()
        except Exception: pass

    @property
    def available(self) -> bool:
        return self._clock() >= self._down_until

    # ------------------------------------------------------------------ requests
    def _post(self, path: str, body: dict, timeout: float | None) -> dict:
        r = self._c.post(path, json=body, timeout=timeout) if timeout else self._c.post(path, json=body)
        if r.status_code >= 400:
            msg = ""
            try: msg = str(r.json().get("error") or "")
            except Exception: pass
            raise EmbeddingError(f"HTTP {r.status_code}{': ' + msg[:200] if msg else ''}")
        return r.json()

    def _ollama(self, texts: list, timeout: float | None) -> list:
        if not self._legacy:
            try:
                j = self._post("/api/embed", {"model": self.model, "input": texts, "truncate": True, "keep_alive": self._keep}, timeout)
                vecs = j.get("embeddings")
                if isinstance(vecs, list) and len(vecs) == len(texts): return vecs
                raise EmbeddingError("the engine answered /api/embed without embeddings")
            except EmbeddingError as e:
                if not str(e).startswith("HTTP 404") or "model" in str(e).lower(): raise
                self._legacy = True                                      # an old Ollama: the route itself is missing
        out = []
        for t in texts:
            j = self._post("/api/embeddings", {"model": self.model, "prompt": t, "keep_alive": self._keep}, timeout)
            v = j.get("embedding")
            if not isinstance(v, list) or not v: raise EmbeddingError("the engine answered /api/embeddings without an embedding")
            out.append(v)
        return out

    def _openai(self, texts: list, timeout: float | None) -> list:
        j = self._post("/embeddings", {"model": self.model, "input": texts}, timeout)
        data = j.get("data")
        if not isinstance(data, list) or len(data) != len(texts): raise EmbeddingError("the engine answered /embeddings without one vector per text")
        data = sorted(data, key=lambda d: d.get("index", 0)) if all(isinstance(d, dict) and "index" in d for d in data) else data
        return [d.get("embedding") for d in data]

    def embed(self, texts: list, *, timeout: float | None = None) -> list:
        """Unit vectors, one per text. Raises EmbeddingError (and backs off) when the engine fails."""
        texts = [(t or " ")[:MAX_INPUT_CHARS] for t in texts]
        out = []
        for i in range(0, len(texts), BATCH):
            part = texts[i:i + BATCH]
            try:
                raw = self._ollama(part, timeout) if self.kind == "ollama" else self._openai(part, timeout)
                vecs = []
                for v in raw:
                    if not isinstance(v, list) or not v or not all(isinstance(x, (int, float)) for x in v): raise EmbeddingError("malformed embedding")
                    vecs.append(normalise([float(x) for x in v]))
            except Exception as e:
                self.stats.failures += 1
                self.stats.last_error = str(e)[:300] if isinstance(e, EmbeddingError) else type(e).__name__
                self._down_until = self._clock() + self._backoff
                raise e if isinstance(e, EmbeddingError) else EmbeddingError(self.stats.last_error) from e
            self.stats.requests += 1; self.stats.texts += len(part); self.stats.dims = len(vecs[0]) if vecs else self.stats.dims
            out.extend(vecs)
        self._down_until = 0.0
        return out

    def __call__(self, text: str) -> list:
        """MemoryStore's embedder contract: one text -> one vector (raises on failure)."""
        return self.embed([text])[0]

    def query(self, text: str) -> list | None:
        """A search query's vector, or None (cached; short timeout; never raises). Used on the chat path."""
        key = (text or "").strip()[:2000]
        if not key: return None
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key); return self._cache[key]
        if not self.available: return None
        try: v = self.embed([key], timeout=self._qt)[0]
        except Exception: return None
        with self._lock:
            self._cache[key] = v
            while len(self._cache) > QUERY_CACHE: self._cache.popitem(last=False)
        return v
