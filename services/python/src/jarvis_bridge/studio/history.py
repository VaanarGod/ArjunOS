# SPDX-License-Identifier: MIT
# Copied/adapted from Hermes Agent persistence/sqlite/conversation/_store/search.py (_sanitize_fts5_query, _or_relaxed_query:
# FTS5 query sanitising and the any-term relaxation), tools/session_search_tool.py (search, then an optional model summary of
# the hits) and agent/trajectory.py (ShareGPT JSONL export with redaction at the file boundary). Copyright (c) 2025 Nous Research.
# Changes for ArjunOS: the index is built from the app's own conversation JSON files (and specialist chats) into a separate
# SQLite FTS5 file that can be deleted and rebuilt at any time; summaries use a LOCAL model and fence the hits as untrusted.
"""Search across all past conversations, and export them as training data (ShareGPT JSONL) for the user's own fine-tuning."""
from __future__ import annotations
import json, re, sqlite3, threading, time
from datetime import datetime
from pathlib import Path
from ..security.redact import redact_text, redact

MAX_FTS5_QUERY_CHARS = 500
_FTS5_SPECIAL_CHARS = '+{}():"^@/#&|~[]<>,;!?$=\\\''
_FTS5_SPECIAL = re.compile(f"[{re.escape(_FTS5_SPECIAL_CHARS)}]")
_QUOTED = re.compile(r'"[^"]*"')
_TOKEN = re.compile(r'"[^"]+"|\S+')

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, conv_id TEXT);
CREATE TABLE IF NOT EXISTS convs(id TEXT PRIMARY KEY, title TEXT, source TEXT, model TEXT, created REAL, updated REAL, path TEXT);
CREATE TABLE IF NOT EXISTS msgs(rowid INTEGER PRIMARY KEY, conv_id TEXT, idx INTEGER, role TEXT, ts REAL, content TEXT);
CREATE INDEX IF NOT EXISTS msgs_conv ON msgs(conv_id);
CREATE VIRTUAL TABLE IF NOT EXISTS msgs_fts USING fts5(content, content='msgs', content_rowid='rowid', tokenize='porter unicode61');
"""


def sanitize_query(query: str) -> str:
    """User input for FTS5 MATCH (raw special characters raise): keep paired quoted phrases, strip unmatched specials,
    quote dotted/hyphenated terms."""
    q = (query or "")[:MAX_FTS5_QUERY_CHARS]
    held: list = []
    def hold(m):
        held.append(m.group(0)); return f"\x00Q{len(held) - 1}\x00"
    s = _QUOTED.sub(hold, q).replace('"', " ")                       # 1. protect balanced phrases; a stray quote becomes a space
    s = _FTS5_SPECIAL.sub(" ", s)                                     # 2. strip FTS5-special characters
    s = re.sub(r"\*+", "*", s); s = re.sub(r"(^|\s)\*", r"\1", s)     # 3. prefix stars need a character before them
    s = re.sub(r"(?i)^(AND|OR|NOT)\b\s*", "", s.strip())              # 4. no dangling operators
    s = re.sub(r"(?i)\s+(AND|OR|NOT)\s*$", "", s.strip())
    out = []
    for tok in s.split():                                             # 5. dotted/hyphenated terms become phrases; other punctuation goes
        if tok.startswith("\x00Q"): out.append(tok); continue
        if re.fullmatch(r"\w+(?:[._-]\w+)+", tok): out.append(f'"{tok}"'); continue
        clean = re.sub(r"[^\w*]", "", tok)
        if clean and clean != "*": out.append(clean)
    s = " ".join(out)
    for i, part in enumerate(held): s = s.replace(f"\x00Q{i}\x00", part)   # 6. restore phrases
    return s.strip()


def or_relaxed(query: str) -> str | None:
    units = []
    for tok in _TOKEN.findall(query):
        up = tok.upper()
        if up in ("OR", "NOT"): return None
        if up != "AND": units.append(tok)
    return " OR ".join(units) if len(units) >= 2 else None


def _ts(v) -> float:
    if isinstance(v, (int, float)): return float(v) + (978307200 if v < 1e9 else 0)     # Swift's default reference date
    try: return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError): return 0.0


class HistoryIndex:
    """FTS5 index over conversation files. `sources` maps a label to a folder of *.json conversations."""
    def __init__(self, db_path: Path, sources: dict):
        self.sources = {k: Path(v) for k, v in sources.items()}
        self._db = sqlite3.connect(str(db_path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock: self._db.executescript(SCHEMA); self._db.commit()
        self.last_sync = 0.0

    # ---- indexing ----
    def sync(self, *, force: bool = False) -> dict:
        """Re-reads only changed files. Cheap enough to run before every search (at most every 5 s)."""
        if not force and time.time() - self.last_sync < 5: return {"changed": 0}
        changed = removed = 0
        seen: set = set()
        with self._lock:
            known = {r["path"]: (r["mtime"], r["size"]) for r in self._db.execute("SELECT path, mtime, size FROM files")}
            for label, folder in self.sources.items():
                try: files = sorted(folder.glob("*.json")) if folder.is_dir() else []
                except OSError: files = []
                for f in files:
                    try: st = f.stat()
                    except OSError: continue
                    seen.add(str(f))
                    if known.get(str(f)) == (st.st_mtime, st.st_size) and not force: continue
                    self._index_file(f, label, st); changed += 1
            for p in set(known) - seen:
                self._drop_file(p); removed += 1
            self._db.commit()
        self.last_sync = time.time()
        return {"changed": changed, "removed": removed}

    def _drop_file(self, path: str):
        r = self._db.execute("SELECT conv_id FROM files WHERE path=?", (path,)).fetchone()
        if r:
            for m in self._db.execute("SELECT rowid, content FROM msgs WHERE conv_id=?", (r["conv_id"],)).fetchall():
                self._db.execute("INSERT INTO msgs_fts(msgs_fts, rowid, content) VALUES('delete', ?, ?)", (m["rowid"], m["content"]))
            self._db.execute("DELETE FROM msgs WHERE conv_id=?", (r["conv_id"],))
            self._db.execute("DELETE FROM convs WHERE id=?", (r["conv_id"],))
        self._db.execute("DELETE FROM files WHERE path=?", (path,))

    def _index_file(self, f: Path, label: str, st):
        self._drop_file(str(f))
        try: d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError): return
        if not isinstance(d, dict) or d.get("temporary"): return
        cid = f"{label}:{d.get('id') or f.stem}"
        self._db.execute("INSERT OR REPLACE INTO convs(id,title,source,model,created,updated,path) VALUES(?,?,?,?,?,?,?)",
                         (cid, str(d.get("title") or "Untitled")[:200], label, str(d.get("model") or "")[:200], _ts(d.get("createdAt") or d.get("created")),
                          _ts(d.get("updatedAt") or d.get("updated")), str(f)))
        for i, m in enumerate(d.get("messages") or []):
            if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"): continue
            text = str(m.get("content") or "")[:200_000]
            if not text.strip(): continue
            cur = self._db.execute("INSERT INTO msgs(conv_id, idx, role, ts, content) VALUES(?,?,?,?,?)", (cid, i, m["role"], _ts(m.get("createdAt")), text))
            self._db.execute("INSERT INTO msgs_fts(rowid, content) VALUES(?, ?)", (cur.lastrowid, text))
        self._db.execute("INSERT OR REPLACE INTO files(path, mtime, size, conv_id) VALUES(?,?,?,?)", (str(f), st.st_mtime, st.st_size, cid))

    # ---- search ----
    def search(self, query: str, *, limit: int = 20, role: str | None = None, source: str | None = None, sort: str = "relevance") -> dict:
        self.sync()
        q = sanitize_query(query)
        if not q: return {"query": query, "hits": [], "relaxed": False}
        hits = self._run(q, limit, role, source, sort); relaxed = False
        if not hits and (alt := or_relaxed(q)):
            hits = self._run(alt, limit, role, source, sort); relaxed = bool(hits)
        return {"query": query, "hits": hits, "relaxed": relaxed}

    def _run(self, q: str, limit: int, role, source, sort) -> list:
        where, args = ["msgs_fts MATCH ?"], [q]
        if role in ("user", "assistant"): where.append("m.role = ?"); args.append(role)
        if source: where.append("c.source = ?"); args.append(source)
        order = {"newest": "m.ts DESC", "oldest": "m.ts ASC"}.get(sort, "bm25(msgs_fts)")
        sql = (f"SELECT m.conv_id, m.idx, m.role, m.ts, c.title, c.source, c.model, "
               f"snippet(msgs_fts, 0, '[', ']', ' … ', 18) AS snip FROM msgs_fts JOIN msgs m ON m.rowid = msgs_fts.rowid "
               f"JOIN convs c ON c.id = m.conv_id WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?")
        with self._lock:
            try: rows = self._db.execute(sql, (*args, max(1, min(int(limit), 100)))).fetchall()
            except sqlite3.OperationalError: return []
        return [{"conversation_id": r["conv_id"].split(":", 1)[1], "source": r["source"], "title": r["title"], "message_index": r["idx"],
                 "role": r["role"], "timestamp": r["ts"], "model": r["model"], "snippet": redact_text(r["snip"])} for r in rows]

    def stats(self) -> dict:
        self.sync()
        with self._lock:
            c = self._db.execute("SELECT COUNT(*) FROM convs").fetchone()[0]; m = self._db.execute("SELECT COUNT(*) FROM msgs").fetchone()[0]
        return {"conversations": c, "messages": m, "sources": {k: str(v) for k, v in self.sources.items()}}

    def conversation(self, source: str, cid: str) -> dict | None:
        with self._lock:
            r = self._db.execute("SELECT path FROM convs WHERE id=?", (f"{source}:{cid}",)).fetchone()
        if not r: return None
        try: return json.loads(Path(r["path"]).read_text(encoding="utf-8"))
        except (OSError, ValueError): return None

    def all_conversations(self) -> list:
        self.sync()
        with self._lock: rows = self._db.execute("SELECT id, title, source, model, updated, path FROM convs ORDER BY updated DESC").fetchall()
        return [dict(r) for r in rows]

    def recent_user_messages(self, limit: int = 40) -> list:
        self.sync()
        with self._lock:
            rows = self._db.execute("SELECT content FROM msgs WHERE role='user' ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
        return [r["content"] for r in reversed(rows)]

    def user_rows(self, days: int = 28) -> list:
        """(text, timestamp, conversation) for the person's own messages in the last `days` days (never assistant text)."""
        self.sync()
        with self._lock:
            rows = self._db.execute("SELECT content, ts, conv_id FROM msgs WHERE role='user' AND ts >= ? ORDER BY ts",
                                    (time.time() - days * 86400,)).fetchall()
        return [(r["content"][:2000], r["ts"], r["conv_id"]) for r in rows]

    def close(self):
        with self._lock: self._db.close()


def summary_prompt(query: str, hits: list) -> str:
    from ..security.untrusted import wrap_untrusted
    body = "\n".join(f"- [{h['title']} · {h['role']}] {h['snippet']}" for h in hits[:20])
    return ("The user searched their past conversations for: " + query[:300] + "\n\nMatching excerpts:\n" + wrap_untrusted("past conversations", body) +
            "\n\nIn at most 6 short bullet points, say what these past conversations concluded about the search topic, naming the "
            "conversation title for each point. Only use the excerpts; if they do not answer it, say so.")


# ---------------------------------------------------------------- trajectories (ShareGPT JSONL)
ROLE = {"system": "system", "user": "human", "assistant": "gpt"}


def to_sharegpt(conv: dict, *, system_prompt: str | None = None) -> dict | None:
    turns = []
    if system_prompt: turns.append({"from": "system", "value": system_prompt})
    for m in conv.get("messages") or []:
        if not isinstance(m, dict) or m.get("role") not in ROLE or m.get("role") == "system": continue
        text = str(m.get("content") or "").strip()
        if text: turns.append({"from": ROLE[m["role"]], "value": text})
    if not any(t["from"] == "gpt" for t in turns): return None
    return redact({"conversations": turns, "timestamp": datetime.fromtimestamp(_ts(conv.get("updatedAt") or 0) or time.time()).isoformat(),
                   "model": conv.get("model") or "", "completed": True, "title": conv.get("title") or ""})


def export_jsonl(index: HistoryIndex, ids: list | None, *, system_prompt: str | None = None, max_bytes: int = 50 * 2**20) -> tuple[str, int]:
    out, n, size = [], 0, 0
    wanted = set(ids or [])
    for c in index.all_conversations():
        cid = c["id"].split(":", 1)[1]
        if wanted and cid not in wanted: continue
        try: conv = json.loads(Path(c["path"]).read_text(encoding="utf-8"))
        except (OSError, ValueError): continue
        entry = to_sharegpt(conv, system_prompt=system_prompt)
        if entry is None: continue
        line = json.dumps(entry, ensure_ascii=False)
        size += len(line) + 1
        if size > max_bytes: break
        out.append(line); n += 1
    return ("\n".join(out) + ("\n" if out else "")), n
