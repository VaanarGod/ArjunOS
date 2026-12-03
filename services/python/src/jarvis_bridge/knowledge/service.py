# SPDX-License-Identifier: AGPL-3.0-only
"""KnowledgeService: the one object the rest of the bridge talks to for knowledge mapping.

Orchestration written for ArjunOS around the ported pieces (see runner.py, triage.py, kbvault.py, imessage.py, files.py, which follow Sentient OS):
  * nothing is read until the user has switched the feature on AND consented, and only the sources they chose (chats are opt-in per chat)
  * one run at a time, cancellable between items, resumable (the pointers live in the cycle store)
  * the knowledge base is rebuilt from the stored summaries after every run and can be rebuilt without reading any source (`build`)
  * chat retrieval reuses ArjunOS's own vault index (`obsidian.index.VaultIndex`): the knowledge base is just a Markdown folder
  * audit entries carry counts only: never message text, file paths, contact names or summaries
Everything fails soft: a missing source or permission is reported as an issue and never breaks chat.
"""
from __future__ import annotations
import asyncio, hashlib, json, threading, time
from dataclasses import dataclass, field
from pathlib import Path
from ..obsidian.index import SEMANTIC_CONTEXT, VaultIndex, query_words
from ..obsidian.vault import Vault, VaultError
from ..security.redact import redact_text
from ..security.untrusted import wrap_untrusted
from . import graph as kgraph, kbvault, topics as ktopics
from .photos import PhotosSource, photos_dir
from .chatwindow import ChatLimits
from .cyclestore import CommitOutcome, CycleStore, NoteDraft
from .files import build_sources
from .imessage import IMessageSource
from .notes import NotesSource
from .whatsapp import WhatsAppSource
from .activity import ActivityLog, describe as describe_item
from .runner import Mode, Progress, RunOptions, run as run_pipeline

REFRESH_EVERY = 20.0
GRAPH_REFRESH_EVERY = 5.0              # the map asks often (it follows the folder live), so the folder is re-checked at most this often
DEFAULT_KB = "ArjunOS Knowledge Base"


class KnowledgeError(Exception):
    """A request that cannot be served right now; `status` is the HTTP status the API should use."""
    def __init__(self, status: int, message: str):
        super().__init__(message); self.status = status


@dataclass
class KnowledgeContext:
    text: str = ""
    uses: list = field(default_factory=list)       # [{"path","title","heading"}]


class KnowledgeService:
    def __init__(self, settings, state_dir: str | Path, audit=None, clock=time.time, *, messages_db=None, contacts_root=None, home=None,
                 whatsapp_db=None, notes_db=None):
        self.settings, self._audit, self._clock = settings, audit, clock
        self.state_dir = Path(state_dir); self.state_dir.mkdir(parents=True, exist_ok=True)
        self.messages_db, self.contacts_root, self.home = messages_db, contacts_root, home
        self.whatsapp_db, self.notes_db = whatsapp_db, notes_db
        self.store = CycleStore(self.state_dir / "knowledge.db", clock)
        self.index = VaultIndex(self.state_dir / "knowledge_index.db")
        self.activity = ActivityLog(self.state_dir / "knowledge_activity.jsonl")   # kept/skipped/sensitive per item, described only (no content)
        self.run_hooks: list = []                          # [(async on_start(), async on_end())]: e.g. WhatsApp connects only while a scan runs
        self.embedder_provider = None                      # () -> Embedder | None: semantic search's embedding model (e.g. nomic-embed-text), for topics
        self.describe_provider = None                      # async () -> (async (prompt, image_b64) -> text) | None: the knowledge model when it can see photos
        self.ocr_provider = None                           # async () -> (async pages -> text) | None: set by the bridge when a local vision model can read scans
        self._run_lock = threading.Lock()
        self._cancel = threading.Event()
        self.running = False
        self.progress = Progress()
        self._vault: Vault | None = None
        self._last_refresh = 0.0
        self._pending = 0                                  # notes the index has not caught up with yet (a huge folder is indexed over a few calls)
        self._scan_cost = 0.0                              # seconds the last re-check of the folder took (sets how often the map re-checks)
        self.last_run: dict | None = None
        try: self.last_run = json.loads(self.store.get_meta("last_run") or "null")
        except ValueError: self.last_run = None

    def has_run_before(self) -> bool:
        """True once a run has finished on this Mac (persisted). The scheduler only continues analyses the user has started."""
        try: return bool(json.loads(self.store.get_meta("last_run") or "null"))
        except ValueError: return False

    def lifetime(self) -> dict:
        try: s = json.loads(self.store.get_meta("lifetime") or "{}")
        except ValueError: s = {}
        return {k: int(s.get(k) or 0) for k in ("runs", "read", "kept", "junk", "sensitive")} | {"since": s.get("since")}

    def _bump_lifetime(self, p: Progress) -> None:
        s = self.lifetime(); s["since"] = s["since"] or self._clock()
        s["runs"] += 1; s["read"] += p.done; s["kept"] += p.survivors; s["junk"] += p.junk; s["sensitive"] += p.sensitive
        self.store.set_meta("lifetime", json.dumps(s))                                  # counts only: never any content

    def close(self) -> None:
        self.store.close()
        try: self.index.close()
        except Exception: pass

    # ------------------------------------------------------------ configuration
    @property
    def cfg(self): return self.settings.value

    def kb_root(self) -> Path:
        p = (self.cfg.knowledge_path or "").strip()
        return Path(p).expanduser() if p else (Path(self.home) if self.home else Path.home()) / DEFAULT_KB

    @property
    def active(self) -> bool:
        return bool(self.cfg.knowledge_enabled and self.cfg.knowledge_consented)

    def _log(self, decision: str, **detail) -> None:
        if self._audit:
            try: self._audit(actor="user", decision=decision, detail=detail)
            except Exception: pass

    def connectors(self) -> list:
        c = self.cfg
        out = []
        if c.knowledge_imessage and c.knowledge_imessage_chats:
            limits = ChatLimits(lookback_days=c.knowledge_imessage_days, max_window_bytes=c.knowledge_window_bytes, num_ctx=c.knowledge_num_ctx)
            out.append(IMessageSource(set(c.knowledge_imessage_chats), db_path=self.messages_db, limits=limits, contacts_root=self.contacts_root, now=self._clock))
        if c.knowledge_whatsapp and c.knowledge_whatsapp_chats:
            limits = ChatLimits(lookback_days=c.knowledge_imessage_days, max_window_bytes=c.knowledge_window_bytes, num_ctx=c.knowledge_num_ctx)
            out.append(WhatsAppSource(set(c.knowledge_whatsapp_chats), db_path=self.whatsapp_db, limits=limits, now=self._clock))
        if c.knowledge_notes:
            out.append(NotesSource(db_path=self.notes_db, now=self._clock))
        if getattr(c, "knowledge_photos", False):                                    # exported by the app with PhotoKit (knowledge/photos.py)
            out.append(PhotosSource(photos_dir(self.state_dir), days=getattr(c, "knowledge_photos_days", 730), now=self._clock))
        out += build_sources(c.knowledge_folders, exclude=[self.kb_root()], home=self.home, now=self._clock)
        return out

    # ------------------------------------------------------------ status and checks
    def status(self) -> dict:
        c = self.cfg
        st = self.index.stats() if self._vault_now() is not None else {"notes": 0, "chunks": 0}
        return {"enabled": c.knowledge_enabled, "consented": c.knowledge_consented, "active": self.active, "path": str(self.kb_root()),
                "model": c.knowledge_model, "running": self.running, "progress": vars(self.progress).copy(),
                "selected": {"imessage_chats": len(c.knowledge_imessage_chats) if c.knowledge_imessage else 0, "folders": list(c.knowledge_folders),
                             "whatsapp_chats": len(c.knowledge_whatsapp_chats) if c.knowledge_whatsapp else 0, "notes": bool(c.knowledge_notes)},
                "kept": self.store.counts(), "knowledge_notes": st["notes"], "last_run": self.last_run, "lifetime": self.lifetime()}

    def check_sources(self) -> list:
        """Explicit readiness check (copies the Messages database once, so it is not part of the cheap status poll)."""
        c, out = self.cfg, []
        if c.knowledge_imessage:
            ok, msg = IMessageSource(set(), db_path=self.messages_db).check()
            out.append({"source": "imessage", "selected": bool(c.knowledge_imessage_chats), "ready": ok, "message": msg})
        if c.knowledge_whatsapp:
            ok, msg = WhatsAppSource(set(), db_path=self.whatsapp_db).check()
            out.append({"source": "whatsapp", "selected": bool(c.knowledge_whatsapp_chats), "ready": ok, "message": msg})
        if c.knowledge_notes:
            ok, msg = NotesSource(db_path=self.notes_db).check()
            out.append({"source": "notes", "selected": True, "ready": ok, "message": msg})
        for s in build_sources(c.knowledge_folders, home=self.home):
            ok, msg = s.check()
            out.append({"source": "files", "label": s.label, "ready": ok, "message": msg})
        return out

    def list_chats(self) -> list:
        """The chat picker rows. Needs Full Disk Access."""
        from .sqlite_util import SourceError
        try:
            chats = IMessageSource(set(), db_path=self.messages_db, limits=ChatLimits(lookback_days=self.cfg.knowledge_imessage_days),
                                   contacts_root=self.contacts_root).list_chats()
        except SourceError as e:
            raise KnowledgeError(409 if e.code in ("fda", "missing") else 502, str(e)) from e
        return [{"id": ci.id, "name": ci.name, "is_group": ci.is_group, "messages": ci.message_count, "last_active": ci.last_active.timestamp(),
                 "saved": ci.is_saved} for ci in chats]

    def list_whatsapp_chats(self) -> list:
        """The WhatsApp chat picker rows. Needs Full Disk Access."""
        from .sqlite_util import SourceError
        try:
            chats = WhatsAppSource(set(), db_path=self.whatsapp_db, limits=ChatLimits(lookback_days=self.cfg.knowledge_imessage_days)).list_chats()
        except SourceError as e:
            raise KnowledgeError(409 if e.code in ("fda", "missing") else 502, str(e)) from e
        return [{"id": ci.id, "name": ci.name, "is_group": ci.is_group, "messages": ci.message_count, "last_active": ci.last_active.timestamp()} for ci in chats]

    # ------------------------------------------------------------ running
    def cancel(self) -> bool:
        if not self.running: return False
        self._cancel.set(); return True

    def preflight(self, mode: str = "auto") -> list:
        """Everything that can be refused BEFORE a run starts, so the API can answer with a real status. Returns the connectors."""
        c = self.cfg
        if not c.knowledge_enabled: raise KnowledgeError(409, "The knowledge base is turned off in Settings.")
        if not c.knowledge_consented: raise KnowledgeError(409, "Consent is needed first: ArjunOS reads the messages and files you choose and summarizes them with a local model.")
        try: Mode(mode)
        except ValueError: raise KnowledgeError(400, "mode must be auto, initial or iterative.") from None
        conns = self.connectors()
        if not conns: raise KnowledgeError(409, "Choose at least one source: some chats, Apple Notes or some folders.")
        if self.running: raise KnowledgeError(409, "An analysis is already running.")
        return conns

    async def run(self, generate, *, mode: str = "auto", max_items: int | None = None) -> dict:
        c = self.cfg
        conns = self.preflight(mode)
        m = Mode(mode)
        if not self._run_lock.acquire(blocking=False): raise KnowledgeError(409, "An analysis is already running.")
        self._cancel.clear(); self.running = True; self.progress = Progress()
        started = []
        try:
            for on_start, on_end in list(self.run_hooks):
                try: await on_start(); started.append(on_end)
                except Exception: pass                    # a hook never stops the analysis
            ocr = None
            if self.ocr_provider is not None:
                try: ocr = await self.ocr_provider()
                except Exception: ocr = None
            describe = None
            if self.describe_provider is not None and getattr(c, "knowledge_photos", False):
                try: describe = await self.describe_provider()
                except Exception: describe = None
            opts = RunOptions(mode=m, max_items=int(max_items or c.knowledge_max_items_per_run),
                              limits=ChatLimits(lookback_days=c.knowledge_imessage_days, max_window_bytes=c.knowledge_window_bytes, num_ctx=c.knowledge_num_ctx), ocr=ocr, describe=describe,
                              on_item=lambda cand, verdict, reason, title, **kw: self.activity.add(describe_item(cand, verdict, reason, title, now=self._clock(), **kw)))
            def on_progress(p: Progress): self.progress = p
            res = await run_pipeline(conns, self.store, generate, opts, on_progress=on_progress, cancelled=self._cancel.is_set, today=self._clock)
            self.progress = res.progress
            report = await self.build(generate)
            summary = {"finished": self._clock(), "mode": m.value, "done": res.progress.done, "kept": res.progress.survivors, "junk": res.progress.junk,
                       "sensitive": res.progress.sensitive, "failed": res.progress.failed, "extraction_failed": res.progress.extraction_failed,
                       "capped": res.capped, "cancelled": res.cancelled, "disk_full": res.disk_full, "model_unavailable": res.model_unavailable,
                       "issues": res.issues, "warnings": res.warnings, "seconds": round(res.seconds, 1), "knowledge": report}
            self.last_run = summary
            self.store.set_meta("last_run", json.dumps(summary))
            self._bump_lifetime(res.progress)
            self._log("knowledge_run", mode=m.value, done=res.progress.done, kept=res.progress.survivors, junk=res.progress.junk, sensitive=res.progress.sensitive,
                      failed=res.progress.failed, issues=[i["code"] for i in res.issues])        # counts and codes only
            return summary
        finally:
            self.running = False; self._run_lock.release()
            for on_end in started:
                try: await on_end()
                except Exception: pass

    async def keep_anyway(self, entry_id: str) -> dict:
        """The owner overrides a skip from the activity log: the model's summary of that item becomes a note."""
        if self.running: raise KnowledgeError(409, "Wait for the running analysis to finish, then try again.")
        e = await asyncio.to_thread(self.activity.find, entry_id)
        if not e or not e.get("keep") or not e.get("understood"): raise KnowledgeError(404, "That item can't be kept: the model wrote nothing about it.")
        k = e["keep"]
        draft = NoteDraft(k["item_id"], k["bucket"], e.get("kind", ""), k.get("folder", ""), k.get("source_id", ""), k.get("title") or "Kept item",
                          e["understood"], float(e.get("date") or 0), bool(k.get("is_group")), k.get("meta") or {})
        if self.store.add_note(draft) != CommitOutcome.SAVED: raise KnowledgeError(507, "Couldn't save the note. Is the disk full?")
        self.activity.mark_kept(entry_id)
        self._log("knowledge_keep_anyway", source=e.get("kind", ""))                     # no names or text in the audit log
        try: await self.build(None)
        except Exception: return {"kept": True, "rebuilt": False}         # saved; the next run or rebuild writes the file
        return {"kept": True, "rebuilt": True}

    async def build(self, generate=None) -> dict:
        """(Re)assemble the knowledge base from the stored summaries. Reads no source."""
        notes = self.store.notes()
        portrait = None
        sig = hashlib.sha256("\n".join(f"{n.item_id}:{n.summary}" for n in sorted(notes, key=lambda n: n.item_id)).encode()).hexdigest()
        if self.store.get_meta("portrait_sig") == sig and self.cfg.knowledge_portrait:
            portrait = self.store.get_meta("portrait") or None                       # same summaries as last time: no model call
        elif generate is not None and self.cfg.knowledge_portrait:
            prompt = kbvault.portrait_prompt(notes)
            if prompt:
                try: portrait = _sane_portrait(await generate(prompt, json=False))
                except Exception: portrait = None                                   # the deterministic fallback line is used
                if portrait: self.store.set_meta("portrait", portrait); self.store.set_meta("portrait_sig", sig)
        try: cached = json.loads(self.store.get_meta("topics") or "{}")
        except ValueError: cached = {}
        cached = {k: v for k, v in cached.items() if isinstance(v, str)} if isinstance(cached, dict) else {}
        emb = None
        if self.embedder_provider is not None:
            try: emb = self.embedder_provider()
            except Exception: emb = None
        topics, learned = await ktopics.assign(notes, cached, generate, embed=emb.embed if emb is not None else None)            # only new items reach the model
        live = {n.item_id for n in notes}
        if {k: v for k, v in learned.items() if k in live} != {k: v for k, v in cached.items() if k in live}:
            self.store.set_meta("topics", json.dumps({k: v for k, v in learned.items() if k in live}))
        files = kbvault.plan(notes, portrait=portrait, now=self._clock(), topics=topics)
        report = await asyncio.to_thread(kbvault.publish, self.kb_root(), files)
        await asyncio.to_thread(self.refresh, force=True)      # a full re-index can take seconds: keep it off the event loop
        return {**report.as_dict(), "notes": len(files), "portrait": "model" if portrait else "fallback"}

    def reset(self, *, delete_files: bool = False) -> dict:
        if self.running: raise KnowledgeError(409, "Stop the running analysis first.")
        self.store.wipe_everything(); self.activity.clear()
        self.store.set_meta("last_run", "null"); self.store.set_meta("lifetime", "{}"); self.store.set_meta("sched", "{}"); self.last_run = None
        removed = kbvault.remove_generated(self.kb_root()) if delete_files else None
        self.refresh(force=True)
        self._log("knowledge_reset", delete_files=bool(delete_files))
        return {"summaries_deleted": True, "files": removed}

    # ------------------------------------------------------------ retrieval (chat)
    def _vault_now(self) -> Vault | None:
        root = self.kb_root()
        if not root.is_dir(): self._vault = None; return None
        if self._vault is None or self._vault.root != root.resolve():
            try: self._vault = Vault(root, "ArjunOS"); self._last_refresh = 0.0
            except VaultError: self._vault = None
        return self._vault

    def refresh(self, *, force: bool = False, max_seconds: float = 20.0) -> dict:
        v = self._vault_now()
        if v is None: return {"notes": 0, "chunks": 0}
        r = self.index.refresh(v, max_seconds=max_seconds, force=force)
        self._last_refresh = self._clock(); self._pending = int(r.get("pending") or 0); return r

    def search(self, query: str, limit: int = 6) -> list:
        if self._vault_now() is None or not (query or "").strip(): return []
        if self._clock() - self._last_refresh >= REFRESH_EVERY: self.refresh(max_seconds=1.5)
        return [{"path": h.rel, "title": h.title, "heading": h.heading or None, "text": redact_text(h.text.strip())[:1500]} for h in self.index.search(query, limit=limit)]

    # ------------------------------------------------------------ the 3D map (read-only: never changes a note, never reads a source)
    def _generated(self) -> set:
        try: return set(kbvault.load_manifest(self.kb_root())["files"])
        except Exception: return set()

    def graph_refresh_interval(self) -> float:
        """How long the folder is trusted between disk re-checks while the map is open: at least GRAPH_REFRESH_EVERY, and long enough that
        re-checking never costs more than about 2.5% of a core (a 3,000-note folder takes ~0.2 s to scan, so it is re-checked every ~8 s)."""
        return min(60.0, max(GRAPH_REFRESH_EVERY, 40.0 * self._scan_cost))

    def _fresh_for_map(self) -> None:
        if self._clock() - self._last_refresh < self.graph_refresh_interval(): return
        t0 = time.perf_counter(); self.refresh(max_seconds=2.0); self._scan_cost = time.perf_counter() - t0

    def graph(self, known: str | None = None, max_nodes: int = kgraph.MAX_NODES, *, similar: bool = False) -> dict:
        """Notes as nodes and [[links]] as edges. With `known` equal to the current version, only {"version", "unchanged": true} comes back.
        similar=True also returns "similar": [[i, j, cosine]] (notes close in meaning, from semantic search vectors). They are a separate
        list, never mixed into "edges", so a map that does not ask for them (or hides them) is unchanged."""
        root = str(self.kb_root())
        if self._vault_now() is None: return kgraph.empty(root, exists=False)
        self._fresh_for_map()
        notes, links = self.index.snapshot()
        out = kgraph.build(notes, links, generated=self._generated(), root=root, known=known, max_nodes=max_nodes, indexing=self._pending > 0)
        if similar and not out.get("unchanged"):
            out["similar"] = kgraph.similar_edges(out.get("nodes", []), self.index.similar_pairs() if self.index.embedder is not None else [])
        return out

    def graph_search(self, query: str, limit: int = 60) -> list:
        """Notes matching a search, best first, each with a one-line excerpt. Used to light up the matches on the map."""
        if self._vault_now() is None or not (query or "").strip(): return []
        self._fresh_for_map()
        words = query_words(query)
        out = []
        for h in self.index.search(query, limit=limit):
            out.append({"path": h.rel, "title": h.title, "excerpt": kgraph.excerpt(h.text, words), "score": round(h.score, 3), "title_match": bool(h.title_match)})
        return out

    def read_note(self, path: str, max_chars: int = 60_000) -> dict:
        """One note in full, for the reader next to the map: its text, where its links lead and which notes link to it."""
        v = self._vault_now()
        if v is None: raise KnowledgeError(404, "The knowledge base folder doesn't exist yet.")
        try: p = v.safe_path((path or "").strip())
        except VaultError as e: raise KnowledgeError(400, str(e)) from None
        if not p.is_file(): raise KnowledgeError(404, "That note doesn't exist any more. It may have been removed or renamed.")
        try: note = v.read_note(v.rel_of(p))
        except VaultError as e: raise KnowledgeError(404, str(e)) from None
        self._fresh_for_map()
        body = note.body.strip()
        cut = len(body) > max_chars
        if cut: body = body[:max_chars].rsplit("\n", 1)[0] + "\n\n[…this note is longer; the rest is not shown here]"
        seen, links = set(), []
        for l in note.links[:120]:
            target = self.index.resolve(l)
            if target in seen and target is not None: continue
            seen.add(target)
            links.append({"name": l, "path": target})
        gen = self._generated()
        return {"path": note.rel, "title": note.title, "category": kgraph.category_of(note.rel, generated=note.rel in gen), "folder": kgraph.folder_of(note.rel),
                "tags": note.tags, "body": redact_text(body), "truncated": cut, "links": links[:60],
                "backlinks": [{"path": r, "title": r.rsplit("/", 1)[-1][:-3] if r.lower().endswith(".md") else r}       # the generated table of contents links to everything: not a real backlink
                      for r in self.index.backlinks(note.rel) if not kgraph.is_index(r, gen)],
                "mtime": note.mtime, "size": note.size, "origin": "arjunos" if note.rel in gen else "yours"}

    def context_for(self, prompt: str, *, budget: int | None = None, limit: int = 4) -> KnowledgeContext:
        """The knowledge-base sections worth showing the model for this question, within a character budget."""
        c = self.cfg
        if not self.active or not c.knowledge_auto_context or not (prompt or "").strip() or self._vault_now() is None: return KnowledgeContext()
        words = query_words(prompt)
        if not words or len(prompt.split()) < 3: return KnowledgeContext()
        if self._clock() - self._last_refresh >= REFRESH_EVERY: self.refresh(max_seconds=1.5)
        need = min(2, len(words))
        keep = [h for h in self.index.search(prompt, limit=limit * 2) if h.rel != "README.md" and (h.title_match or h.matched >= max(need, 2) or len(words) == 1 or h.semantic >= SEMANTIC_CONTEXT)][:limit]
        if not keep: return KnowledgeContext()
        budget = budget or c.knowledge_context_chars
        blocks, uses, used = [], [], 0
        for i, h in enumerate(keep, 1):
            room = budget - used
            if room < 300: break
            text = redact_text(h.text.strip())
            if len(text) > room: text = text[:room].rsplit(" ", 1)[0] + " […]"
            head = f"[{i}] {h.title}" + (f" › {h.heading}" if h.heading else "") + f"  (path: {h.rel})"
            blocks.append(head + "\n" + text); used += len(text) + len(head)
            uses.append({"path": h.rel, "title": h.title, "heading": h.heading or None})
        return KnowledgeContext(wrap_untrusted("personal knowledge base", "\n\n".join(blocks)), uses) if blocks else KnowledgeContext()


def _sane_portrait(text: str) -> str | None:
    """A model-written portrait is accepted only if it looks like prose: not JSON, not empty, not a runaway."""
    t = (text or "").strip().strip('"').strip()
    for lead in ("Portrait:", "portrait:"):
        if t.startswith(lead): t = t[len(lead):].strip()
    if not (40 <= len(t) <= 1500) or t.startswith(("{", "[", "```")): return None
    return t
