# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/note/note_routes.py (create, update with stale-write protection, pin, archive, checklist
# toggle and append, reorder, versions and restore) and core/note_versions.py (bounded version history), for one user
# and a JSON file instead of SQLAlchemy. Due dates become ArjunOS reminders (the shared routines scheduler).
"""Keep-style notes whose checklists are markdown task lines (`- [ ] milk`)."""
from __future__ import annotations
import calendar, json, os, re, threading, time, uuid
from datetime import datetime, timedelta
from pathlib import Path
from .markdown import (apply_items_to_content, append_task_line, derive_note_type, find_task_index, normalize_note_color,
                       parse_task_lines, toggle_task, reminder_body)

MAX_NOTES = 5000
MAX_CONTENT = 200_000
MAX_VERSIONS = 20                                   # Odysseus keeps a bounded history per note
REPEATS = ("none", "daily", "weekly", "monthly", "yearly")
_DUE = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?$")


class NoteError(ValueError):
    def __init__(self, status: int, message: str, note: dict | None = None):
        super().__init__(message); self.status, self.note = status, note


def _now() -> str: return datetime.now().isoformat(timespec="seconds")


def view(n: dict) -> dict:
    """What the app gets: the stored note plus the derived checklist and type (Odysseus _note_to_dict)."""
    tasks = parse_task_lines(n.get("content") or "")
    return {**{k: v for k, v in n.items() if k != "versions"}, "items": [{k: t[k] for k in ("index", "text", "done", "indent")} for t in tasks],
            "note_type": derive_note_type(n.get("note_type"), n.get("content")), "version_count": len(n.get("versions") or [])}


def next_due(due: str, repeat: str, now: datetime | None = None) -> str:
    """Move a repeating due date past now (monthly/yearly keep the day of month, clamped)."""
    now = now or datetime.now()
    fmt = "%Y-%m-%dT%H:%M" if "T" in due else "%Y-%m-%d"
    d = datetime.strptime(due, fmt); anchor = d.day           # monthly/yearly keep the original day (Jan 31 -> Feb 28 -> Mar 31)
    while d <= now:
        if repeat == "daily": d += timedelta(days=1)
        elif repeat == "weekly": d += timedelta(weeks=1)
        elif repeat in ("monthly", "yearly"):
            y, m = (d.year + 1, d.month) if repeat == "yearly" else (d.year + (d.month // 12), d.month % 12 + 1)
            # Clamp to the month's length (an anchor of 1-27 used to leave d unchanged and loop forever).
            d = d.replace(year=y, month=m, day=min(anchor, calendar.monthrange(y, m)[1]))
        else: break
    return d.strftime(fmt)


class NoteStore:
    def __init__(self, path: Path, reminders=None):
        self.path = Path(path); self._lock = threading.RLock(); self.reminders = reminders
        self._notes: dict = {}
        if self.path.exists():
            try: self._notes = {n["id"]: n for n in json.loads(self.path.read_text(encoding="utf-8")).get("notes", [])}
            except (OSError, json.JSONDecodeError, KeyError): self._notes = {}

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"notes": list(self._notes.values())}), encoding="utf-8"); os.replace(tmp, self.path)

    # ---- reads ----
    def list(self, *, archived: bool = False, q: str = "", label: str = "") -> list[dict]:
        with self._lock:
            rows = [n for n in self._notes.values() if bool(n.get("archived")) == archived]
            if label: rows = [n for n in rows if (n.get("label") or "") == label]
            if q:
                ql = q.lower(); rows = [n for n in rows if ql in (n.get("title") or "").lower() or ql in (n.get("content") or "").lower()]
            rows.sort(key=lambda n: (not n.get("pinned"), n.get("sort_order") or 0, -(time.mktime(time.strptime(n["updated_at"], "%Y-%m-%dT%H:%M:%S")))))
            return [view(n) for n in rows]

    def get(self, nid: str) -> dict:
        with self._lock:
            n = self._notes.get(nid)
            if n is None: raise NoteError(404, "No such note.")
            return n

    def labels(self) -> list[str]:
        with self._lock: return sorted({n["label"] for n in self._notes.values() if n.get("label")})

    # ---- writes ----
    def _check(self, n: dict):
        if len(n.get("content") or "") > MAX_CONTENT or len(n.get("title") or "") > 500: raise NoteError(413, "That note is too long.")
        if n.get("due_date") and not _DUE.match(n["due_date"]): raise NoteError(422, "due_date must look like 2026-12-01 or 2026-12-01T09:30")
        if (n.get("repeat") or "none") not in REPEATS: raise NoteError(422, f"repeat must be one of {REPEATS}")

    def _snapshot(self, n: dict, source: str):
        v = n.setdefault("versions", [])
        v.append({"id": uuid.uuid4().hex[:12], "at": n["updated_at"], "source": source, "title": n.get("title", ""), "content": n.get("content", "")})
        del v[:-MAX_VERSIONS]

    def create(self, *, title: str = "", content: str | None = None, items: list | None = None, color: str | None = None,
               label: str | None = None, pinned: bool = False, due_date: str | None = None, repeat: str = "none",
               source: str = "user", note_type: str = "note") -> dict:
        with self._lock:
            if len(self._notes) >= MAX_NOTES: raise NoteError(409, f"At most {MAX_NOTES} notes.")
            c = content or ""
            if items is not None: c = apply_items_to_content(c, items)
            n = {"id": uuid.uuid4().hex, "title": title or "", "content": c, "note_type": note_type if note_type in ("note", "checklist") else "note",
                 "color": normalize_note_color(color), "label": (label or None), "pinned": bool(pinned), "archived": False,
                 "due_date": due_date or None, "repeat": repeat or "none", "source": source if source in ("user", "agent") else "user",
                 "sort_order": 0, "created_at": _now(), "updated_at": _now(), "reminder_id": None, "versions": []}
            self._check(n); self._notes[n["id"]] = n; self._sync_reminder(n); self._save()
            return view(n)

    def update(self, nid: str, fields: dict, *, base_updated_at: str | None = None) -> dict:
        """A body write (title/content/items) must carry the updated_at the app last saw; a stale one gets a 409 with the current note."""
        with self._lock:
            n = self.get(nid)
            body = any(k in fields for k in ("title", "content", "items"))
            if body and base_updated_at != n["updated_at"]:
                raise NoteError(409, "This note changed elsewhere. Here is the current version.", view(n))
            if body: self._snapshot(n, "user")
            if "items" in fields and fields["items"] is not None:
                fields = {**fields, "content": apply_items_to_content(fields.get("content", n.get("content")), fields.pop("items"))}
            for k in ("title", "content", "label", "pinned", "archived", "due_date", "repeat", "sort_order", "note_type"):
                if k in fields: n[k] = fields[k]
            if "color" in fields: n["color"] = normalize_note_color(fields["color"])
            self._check(n); n["updated_at"] = _now(); self._sync_reminder(n); self._save()
            return view(n)

    def delete(self, nid: str) -> None:
        with self._lock:
            n = self.get(nid); self._drop_reminder(n); del self._notes[nid]; self._save()

    def toggle(self, nid: str, index: int, *, text: str | None = None, done: bool | None = None) -> dict:
        with self._lock:
            n = self.get(nid)
            if not parse_task_lines(n.get("content")): raise NoteError(400, "This note has no checklist.")
            t = find_task_index(n["content"], index, text)
            if t is None: raise NoteError(409, "That checklist item changed elsewhere.", view(n))
            self._snapshot(n, "user")
            n["content"], item = toggle_task(n["content"], t, done); n["updated_at"] = _now(); self._save()
            return {"item": item, "note": view(n)}

    def append(self, nid: str, text: str, indent: int = 0) -> dict:
        text = " ".join((text or "").split())
        if not text: raise NoteError(400, "Type the item first.")
        with self._lock:
            n = self.get(nid); self._snapshot(n, "user")
            n["content"], item = append_task_line(n.get("content"), text, indent or 0)
            self._check(n); n["updated_at"] = _now(); self._save()
            return {"item": item, "note": view(n)}

    def reorder(self, ids: list[str]) -> None:
        with self._lock:
            for i, nid in enumerate(ids):
                if nid in self._notes: self._notes[nid]["sort_order"] = i
            self._save()

    def versions(self, nid: str) -> list[dict]:
        return list(reversed(self.get(nid).get("versions") or []))

    def restore(self, nid: str, vid: str) -> dict:
        with self._lock:
            n = self.get(nid)
            v = next((x for x in n.get("versions") or [] if x["id"] == vid), None)
            if v is None: raise NoteError(404, "No such version.")
            self._snapshot(n, "restore"); n["title"], n["content"] = v["title"], v["content"]; n["updated_at"] = _now(); self._save()
            return view(n)

    def open_tasks(self, limit: int = 50) -> list[dict]:
        """Every unticked checklist item across notes (for the to-do view and the daily brief)."""
        with self._lock:
            out = []
            for n in self._notes.values():
                if n.get("archived"): continue
                for t in parse_task_lines(n.get("content")):
                    if not t["done"]: out.append({"note_id": n["id"], "note_title": n.get("title") or "", "index": t["index"], "text": t["text"], "due_date": n.get("due_date")})
            return out[:limit]

    # ---- reminders (ArjunOS routines) ----
    def _drop_reminder(self, n: dict):
        if n.get("reminder_id") and self.reminders: self.reminders.remove(n["reminder_id"])
        n["reminder_id"] = None

    def _sync_reminder(self, n: dict):
        if not self.reminders: return
        self._drop_reminder(n)
        if not n.get("due_date") or n.get("archived"): return
        due = n["due_date"]
        if n.get("repeat") in ("monthly", "yearly"): due = next_due(due, n["repeat"])
        n["due_date"] = due
        text = reminder_body(n.get("content"))[:1900] or (n.get("title") or "Note")
        n["reminder_id"] = self.reminders.add(title=(n.get("title") or "Note reminder")[:120], message=text, due=due, repeat=n.get("repeat") or "none")

    def rearm_repeating(self):
        """monthly/yearly have no routine schedule: re-plan them as one-time reminders once the last one has passed."""
        with self._lock:
            changed = False
            for n in self._notes.values():
                if n.get("archived") or n.get("repeat") not in ("monthly", "yearly") or not n.get("due_date"): continue
                nd = next_due(n["due_date"], n["repeat"])
                if nd != n["due_date"]:
                    n["due_date"] = nd          # move it on even without a reminder store, so the file isn't rewritten on every list
                    self._sync_reminder(n); changed = True
            if changed: self._save()


class RoutineReminders:
    """Note due dates as ArjunOS reminder routines (notifications only; they never act)."""
    def __init__(self, store_fn, plan_fn):
        self._store, self._plan = store_fn, plan_fn

    def add(self, *, title: str, message: str, due: str, repeat: str) -> str | None:
        st = self._store()
        if st is None: return None
        date, _, hhmm = due.partition("T"); hhmm = hhmm or "09:00"
        if repeat == "daily": sched = {"type": "daily", "at": hhmm}
        elif repeat == "weekly": sched = {"type": "weekly", "at": hhmm, "days": [datetime.strptime(date, "%Y-%m-%d").weekday()]}
        else: sched = {"type": "once", "at": hhmm, "date": date}
        r = st.create(kind="reminder", title=title, message=message, schedule=sched)
        st.save(self._plan(r)); return r.id

    def remove(self, rid: str):
        st = self._store()
        if st is not None: st.delete(rid)
