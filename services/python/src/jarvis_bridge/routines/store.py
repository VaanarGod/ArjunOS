"""Routines and the notifications they produce, in one SQLite file. Validated on the way in; nothing here runs anything."""
from __future__ import annotations
import json, re, sqlite3, threading, time, uuid
from dataclasses import dataclass, asdict, field

KINDS = ("reminder", "brief", "agent", "morning")   # morning: calendar, reminders, mail and weather (routines/morning.py)
DELIVERY = ("whatsapp", "email")                   # email: only to the Mail account's own address
SCHEDULES = ("once", "daily", "weekdays", "weekly", "interval")
MAX_ROUTINES = 100
MAX_NOTIFICATIONS = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS routines(id TEXT PRIMARY KEY, data TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY, routine_id TEXT, title TEXT, body TEXT, created REAL, delivered INTEGER DEFAULT 0, kind TEXT);
CREATE INDEX IF NOT EXISTS notif_created ON notifications(created);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class RoutineError(ValueError):
    pass


@dataclass
class Schedule:
    type: str = "daily"                 # once | daily | weekdays | weekly | interval
    at: str = "08:00"                   # local HH:MM (once/daily/weekdays/weekly)
    date: str = ""                      # once: YYYY-MM-DD (local)
    days: list = field(default_factory=list)   # weekly: 0=Monday .. 6=Sunday
    every_minutes: int = 60             # interval

    def validate(self) -> "Schedule":
        if self.type not in SCHEDULES: raise RoutineError(f"schedule type must be one of {SCHEDULES}")
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", self.at or ""): raise RoutineError("time must look like 08:30")
        if self.type == "once" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", self.date or ""): raise RoutineError("a one-time routine needs a date (YYYY-MM-DD)")
        if self.type == "weekly":
            if not self.days or not all(isinstance(d, int) and 0 <= d <= 6 for d in self.days): raise RoutineError("choose at least one weekday")
            self.days = sorted(set(self.days))
        if self.type == "interval" and not (5 <= int(self.every_minutes) <= 7 * 24 * 60): raise RoutineError("an interval must be between 5 minutes and 7 days")
        self.every_minutes = int(self.every_minutes)
        return self


@dataclass
class Routine:
    id: str
    kind: str                           # reminder | brief
    title: str
    message: str = ""                   # reminder: the text to show; brief: optional extra instructions
    schedule: Schedule = field(default_factory=Schedule)
    enabled: bool = True
    ac_only: bool = False               # brief: only on power
    min_free_mb: int = 2000             # brief: skip when less memory than this is free
    model: str = ""                     # brief: "endpoint|model" (local only); "" = automatic
    agent_id: str = ""                  # agent: the specialist agent that does the work ("" = the assistant itself)
    deliver: list = field(default_factory=list)   # where the result also goes besides a notification: "whatsapp", "email"
    place: str = ""                     # morning: the town or city for the weather
    sections: list = field(default_factory=list)  # morning: which of calendar, reminders, mail, weather ([] = all)
    mail_focus: list | None = None      # morning: senders or words shown first (None = the defaults: the New York Times)
    mail_skip: list | None = None       # morning: senders or words left out (None = the defaults: LinkedIn, ...)
    apple_mail: bool = False            # morning: also unread mail from Apple Mail's accounts (school Exchange accounts)
    ai_summary: bool = True             # morning: a local model sums up the kept mail (loaded for it, unloaded right after)
    created: float = 0.0
    last_run: float | None = None
    last_outcome: str = ""
    next_run: float | None = None

    def validate(self) -> "Routine":
        if self.kind not in KINDS: raise RoutineError(f"kind must be one of {KINDS}")
        self.title = (self.title or "").strip()
        if not self.title or len(self.title) > 120 or "\x00" in self.title: raise RoutineError("give the routine a title (up to 120 characters)")
        self.message = (self.message or "").strip()
        if len(self.message) > 2000 or "\x00" in self.message: raise RoutineError("the message can be up to 2000 characters")
        if self.kind == "reminder" and not self.message: self.message = self.title
        if isinstance(self.schedule, dict): self.schedule = Schedule(**{k: v for k, v in self.schedule.items() if k in Schedule.__dataclass_fields__})
        self.schedule.validate()
        self.enabled, self.ac_only = bool(self.enabled), bool(self.ac_only)
        if not (256 <= int(self.min_free_mb) <= 65536): raise RoutineError("min_free_mb must be between 256 and 65536")
        self.min_free_mb = int(self.min_free_mb)
        m = (self.model or "").strip()
        if len(m) > 300 or (m and "|" not in m): raise RoutineError("model must look like 'endpoint|model'")
        self.model = m
        self.agent_id = str(self.agent_id or "").strip()[:40]
        if self.kind == "agent" and not self.message: raise RoutineError("tell the agent what to do")
        self.deliver = [d for d in (self.deliver or []) if d in DELIVERY]
        self.place = str(self.place or "").strip()[:120]
        self.sections = [x for x in (self.sections or []) if x in ("calendar", "reminders", "mail", "weather")]
        self.apple_mail, self.ai_summary = bool(self.apple_mail), bool(self.ai_summary)
        for k in ("mail_focus", "mail_skip"):
            v = getattr(self, k)
            if v is not None: setattr(self, k, [str(t).strip()[:80] for t in v if str(t).strip()][:40])
        return self

    def as_dict(self) -> dict:
        d = asdict(self); return d


class RoutineStore:
    def __init__(self, path=":memory:", clock=time.time):
        self._db = sqlite3.connect(str(path), check_same_thread=False); self._db.row_factory = sqlite3.Row
        self._lock, self._clock = threading.RLock(), clock
        with self._lock: self._db.executescript(SCHEMA); self._db.commit()

    # routines
    def list(self) -> list:
        with self._lock: rows = self._db.execute("SELECT data FROM routines ORDER BY created").fetchall()
        return [self._load(r["data"]) for r in rows]

    def _load(self, data: str) -> Routine:
        d = json.loads(data); d["schedule"] = Schedule(**d.get("schedule", {}))
        return Routine(**{k: v for k, v in d.items() if k in Routine.__dataclass_fields__})

    def get(self, rid: str) -> Routine | None:
        with self._lock: r = self._db.execute("SELECT data FROM routines WHERE id=?", (rid,)).fetchone()
        return self._load(r["data"]) if r else None

    def save(self, r: Routine) -> Routine:
        r.validate()
        with self._lock:
            exists = self._db.execute("SELECT 1 FROM routines WHERE id=?", (r.id,)).fetchone()
            if not exists and self._db.execute("SELECT COUNT(*) FROM routines").fetchone()[0] >= MAX_ROUTINES: raise RoutineError(f"at most {MAX_ROUTINES} routines")
            self._db.execute("INSERT OR REPLACE INTO routines(id,data,created) VALUES(?,?,?)", (r.id, json.dumps(r.as_dict()), r.created or self._clock()))
            self._db.commit()
        return r

    def create(self, **fields) -> Routine:
        fields.pop("id", None)
        for k in ("created", "last_run", "last_outcome", "next_run"): fields.pop(k, None)
        r = Routine(id="rt_" + uuid.uuid4().hex[:12], created=self._clock(), **fields)
        return self.save(r)

    def delete(self, rid: str) -> bool:
        with self._lock:
            n = self._db.execute("DELETE FROM routines WHERE id=?", (rid,)).rowcount; self._db.commit()
        return n > 0

    # global pause (durable)
    @property
    def paused(self) -> bool:
        with self._lock: r = self._db.execute("SELECT v FROM meta WHERE k='paused'").fetchone()
        return bool(r and r["v"] == "1")

    def set_paused(self, on: bool) -> None:
        with self._lock: self._db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('paused',?)", ("1" if on else "0",)); self._db.commit()

    # notifications
    def notify(self, routine: Routine | None, title: str, body: str, kind: str = "reminder") -> dict:
        nid = "nt_" + uuid.uuid4().hex[:12]
        with self._lock:
            self._db.execute("INSERT INTO notifications(id,routine_id,title,body,created,delivered,kind) VALUES(?,?,?,?,?,0,?)",
                             (nid, routine.id if routine else None, title[:200], body[:20000], self._clock(), kind))
            self._db.execute("DELETE FROM notifications WHERE id NOT IN (SELECT id FROM notifications ORDER BY created DESC LIMIT ?)", (MAX_NOTIFICATIONS,))
            self._db.commit()
        return self.notification(nid)

    def notification(self, nid: str) -> dict | None:
        with self._lock: r = self._db.execute("SELECT * FROM notifications WHERE id=?", (nid,)).fetchone()
        return self._n(r) if r else None

    @staticmethod
    def _n(r) -> dict:
        return {"id": r["id"], "routine_id": r["routine_id"], "title": r["title"], "body": r["body"], "created": r["created"], "delivered": bool(r["delivered"]), "kind": r["kind"]}

    def notifications(self, *, undelivered: bool = False, limit: int = 50) -> list:
        q = "SELECT * FROM notifications" + (" WHERE delivered=0" if undelivered else "") + " ORDER BY created DESC LIMIT ?"
        with self._lock: return [self._n(r) for r in self._db.execute(q, (limit,)).fetchall()]

    def mark_delivered(self, nid: str) -> bool:
        with self._lock:
            n = self._db.execute("UPDATE notifications SET delivered=1 WHERE id=?", (nid,)).rowcount; self._db.commit()
        return n > 0

    def clear_notifications(self) -> int:
        with self._lock:
            n = self._db.execute("DELETE FROM notifications").rowcount; self._db.commit()
        return n
