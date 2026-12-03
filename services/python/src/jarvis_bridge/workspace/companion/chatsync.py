# SPDX-License-Identifier: Apache-2.0
"""Chat history shared between the Mac app and a paired iPhone.

The Mac app keeps one JSON file per conversation (JarvisCore `ConversationStore`, `<UUID>.json`). The phone keeps the same
format. This module lets the phone list, fetch, upload and delete those files through the companion listener; the newer
`updatedAt` wins. A chat the phone deletes is moved to `state/companion_trash/`, never erased. Appearance (design + black
tint) is a tiny record kept here too, so both apps show the same look."""
from __future__ import annotations
import json, os, re, shutil, threading, time
from pathlib import Path

UUID_RE = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")
MAX_CHAT_FILE = 40 * 1024 * 1024
DESIGNS = ("classic", "dark")
TINTS = ("black", "midnight", "ember", "forest", "plum")


def norm_id(cid: str) -> str | None:
    c = (cid or "").strip().upper()
    return c if UUID_RE.match(c) else None


class ChatSync:
    def __init__(self, conversations_dir: Path, trash_dir: Path):
        self.dir, self.trash = Path(conversations_dir), Path(trash_dir)
        self._cache: dict[str, tuple[float, int, dict]] = {}      # file name -> (mtime, size, header)
        self._lock = threading.Lock()

    def _path(self, cid: str) -> Path: return self.dir / f"{cid}.json"

    @staticmethod
    def _header(d: dict) -> dict | None:
        cid = norm_id(str(d.get("id", "")))
        if not cid or not isinstance(d.get("updatedAt"), str) or d.get("temporary"): return None
        return {"id": cid, "title": str(d.get("title") or "")[:200], "createdAt": d.get("createdAt"), "updatedAt": d["updatedAt"],
                "messages": len(d.get("messages") or [])}

    def list(self) -> list[dict]:
        """Headers of every saved chat (no messages). Files are re-read only when they change."""
        out, seen = [], set()
        try: files = [f for f in self.dir.iterdir() if f.suffix == ".json" and norm_id(f.stem)]
        except OSError: return []
        with self._lock:
            for f in files:
                try: st = f.stat()
                except OSError: continue
                seen.add(f.name)
                hit = self._cache.get(f.name)
                if hit and hit[0] == st.st_mtime and hit[1] == st.st_size: h = hit[2]
                else:
                    try: h = self._header(json.loads(f.read_text(encoding="utf-8")))
                    except (OSError, ValueError): h = None
                    if h is None: continue
                    self._cache[f.name] = (st.st_mtime, st.st_size, h)
                out.append(h)
            for k in [k for k in self._cache if k not in seen]: del self._cache[k]
        return sorted(out, key=lambda h: h["updatedAt"], reverse=True)

    def get(self, cid: str) -> bytes | None:
        c = norm_id(cid)
        if not c: return None
        try: return self._path(c).read_bytes()
        except OSError: return None

    def put(self, cid: str, raw: bytes) -> tuple[int, dict]:
        """Saves a chat from the phone. 200 saved; 409 when the Mac's copy is newer (its header is returned); 400 bad data."""
        c = norm_id(cid)
        if not c: return 400, {"error": "bad chat id"}
        if len(raw) > MAX_CHAT_FILE: return 413, {"error": "chat too large"}
        try: d = json.loads(raw)
        except ValueError: return 400, {"error": "not JSON"}
        if not isinstance(d, dict) or not isinstance(d.get("messages"), list): return 400, {"error": "not a chat"}
        h = self._header(d)
        if not h or h["id"] != c: return 400, {"error": "chat id does not match"}
        for m in d["messages"]:
            if not isinstance(m, dict) or not isinstance(m.get("role"), str) or not isinstance(m.get("content"), str): return 400, {"error": "bad message"}
        p = self._path(c)
        with self._lock:
            try: old = self._header(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError): old = None
            if old and old["updatedAt"] > h["updatedAt"]: return 409, {"error": "the Mac has a newer copy", "chat": old}
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f".{c}.{os.getpid()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f: f.write(raw)
            os.replace(tmp, p)
        return 200, {"saved": c, "chat": h}

    def delete(self, cid: str) -> bool:
        """Moves the chat to the trash folder (recoverable)."""
        c = norm_id(cid)
        if not c: return False
        p = self._path(c)
        if not p.exists(): return False
        self.trash.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(self.trash / f"{c}-{int(time.time())}.json"))
        return True


def clean_appearance(d: dict) -> dict | None:
    design, tint = d.get("design"), d.get("tint")
    if design not in DESIGNS or tint not in TINTS: return None
    try: updated = float(d.get("updated") or time.time())
    except (TypeError, ValueError): return None
    return {"design": design, "tint": tint, "updated": updated, "source": str(d.get("source") or "")[:20]}
