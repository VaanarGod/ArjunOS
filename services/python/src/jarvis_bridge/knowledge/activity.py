"""Activity log for the knowledge runs: which items were kept, skipped, left out as sensitive or could not be read, and why.

Each entry describes the item (source, chat or file name, date, message count, reason) and keeps what the model understood:
its one-paragraph summary, never the message text, note text or file contents. For an item that looked sensitive the summary is
passed through mask() (codes, card and ID numbers, keys removed) and no file or note name is shown. The owner can keep a skipped item
anyway ("Keep it anyway"): its summary becomes a note, and an override line records that.
Stored as JSON lines next to knowledge.db, trimmed to the newest MAX_ENTRIES.
"""
from __future__ import annotations
import hashlib, json, threading, time
from pathlib import Path
import re
from ..security.redact import redact_text
from .pii import _CARD, _PASSPORT, _SSN

_CODES = re.compile(r"\b\d(?:[ -]?\d){3,}\b")          # one-time codes, PINs, account and card numbers: any run of 4+ digits


def mask(text: str) -> str:
    """What a sensitive item's summary may show: card, ID, passport numbers and digit codes become ••••, keys and passwords [REDACTED]."""
    for rx in (_SSN, _CARD, _PASSPORT, _CODES): text = rx.sub("••••", text)
    return redact_text(text)

MAX_ENTRIES = 3000

SOURCE_NAMES = {"imessage": "iMessage", "whatsapp": "WhatsApp", "file": "Files", "note": "Apple Notes", "photo": "Photos"}
MESSAGING = {"imessage", "whatsapp"}

STATUS = {"survivor": "kept", "junk": "skipped", "sensitive": "sensitive", "unreadable": "unreadable"}
WHY = {
    "survivor": "Useful, so a short summary went into your knowledge base.",
    "sensitive": "Looked sensitive (for example codes, money, health or private details), so nothing from it was saved.",
    "model_junk": "Nothing worth keeping (small talk, codes, adverts, notifications).",
    "empty_summary": "The model had nothing to summarise.",
    "parse_failed": "The model's answer couldn't be read, so it was skipped to be safe.",
    "unreadable": "Couldn't be opened or read (it may be damaged, empty or locked).",
}


def describe(cand, verdict: str, reason: str, title: str, *, now: float | None = None, understood: str = "", bucket: str = "") -> dict:
    m = cand.metadata or {}
    kind = cand.kind
    source = SOURCE_NAMES.get(kind, kind.title())
    status = STATUS.get(verdict, "skipped")
    if kind in MESSAGING:
        label = m.get("name") or "A chat"                       # the sender or group name
    elif kind == "photo":
        label = f"Photos from {m.get('day', 'one day')}"
    elif status == "sensitive":
        label = f"An item in {m.get('folder')}" if m.get("folder") else "An item"    # no file or note name for sensitive items
    else:
        label = m.get("displayPath") or m.get("name") or "An item"
        if label.startswith(source + " · "): label = label[len(source) + 3:]
    e = {"at": round(now if now is not None else time.time(), 1), "source": source, "kind": kind, "label": label,
         "date": cand.item_date, "status": status, "why": WHY.get(reason if verdict != "survivor" else "survivor", WHY["model_junk"])}
    if kind in MESSAGING and m.get("msgCount"): e["messages"] = int(m["msgCount"]) if str(m["msgCount"]).isdigit() else None
    if kind in MESSAGING and m.get("isGroup") == "1": e["group"] = True
    if status == "kept" and title: e["note"] = title[:120]
    text = " ".join((understood or "").split())[:1200]
    if status == "sensitive": text = mask(text)
    if text: e["understood"] = text
    e["id"] = hashlib.sha1(f"{cand.id}|{e['at']}".encode()).hexdigest()[:16]
    if status in ("skipped", "sensitive") and text and bucket:          # enough to add the note later if the owner keeps it anyway
        e["keep"] = {"item_id": cand.id, "bucket": bucket, "folder": m.get("folder", ""), "source_id": m.get("path") or m.get("chatGuid") or cand.id,
                     "title": (title if status != "sensitive" else "") or f"{label} ({time.strftime('%d %b %Y', time.localtime(cand.item_date))})",
                     "is_group": m.get("isGroup") == "1", "meta": {"name": m.get("name", ""), "msgCount": m.get("msgCount", "")}}
    return e


class ActivityLog:
    def __init__(self, path: str | Path, max_entries: int = MAX_ENTRIES):
        self.path = Path(path); self.max = max_entries; self._lock = threading.Lock(); self._writes = 0

    def add(self, entry: dict) -> None:
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as f: f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._writes += 1
            if self._writes % 200 == 0: self._trim()

    def _trim(self) -> None:
        try: lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError: return
        if len(lines) > self.max: self.path.write_text("\n".join(lines[-self.max:]) + "\n", encoding="utf-8")

    def _all(self) -> list:
        with self._lock:
            try: lines = self.path.read_text(encoding="utf-8").splitlines()
            except OSError: return []
        out = []
        for line in lines:
            try: out.append(json.loads(line))
            except ValueError: continue
        return out

    def entries(self, limit: int = 500, status: str | None = None) -> list:
        rows = self._all()
        kept = {e["override"] for e in rows if "override" in e}
        out = []
        for e in reversed(rows):                                # newest first
            if "override" in e: continue
            if e.get("id") in kept: e["status"] = "kept"; e["overridden"] = True; e.pop("keep", None); e["why"] = "You kept this one anyway."
            if status and e.get("status") != status: continue
            out.append(e)
            if len(out) >= limit: break
        return out

    def find(self, entry_id: str) -> dict | None:
        rows = self._all()
        if any(e.get("override") == entry_id for e in rows): return None
        return next((e for e in rows if e.get("id") == entry_id), None)

    def mark_kept(self, entry_id: str) -> None:
        self.add({"override": entry_id, "at": round(time.time(), 1)})

    def counts(self) -> dict:
        c = {"kept": 0, "skipped": 0, "sensitive": 0, "unreadable": 0}
        for e in self.entries(limit=self.max):
            c[e.get("status", "skipped")] = c.get(e.get("status", "skipped"), 0) + 1
        return c

    def clear(self) -> None:
        with self._lock:
            try: self.path.unlink()
            except OSError: pass
