# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""The pipeline's own durable store: per-bucket pointers + one note per kept item, committed atomically.

Ported from Sentient OS `Ingestion/CycleStore.swift` (a SwiftData store there, SQLite here). Two tables:
  * `bucket_pointer` (durable, one per bucket). Normally the HIGH-WATER MARK: everything at or below (order, tiebreak) is done, everything newer is new.
    During a bucket's FIRST run it also carries a FLOOR: the mark holds the top (the newest item this first run covers) and the floor is the oldest item done so
    far, sinking one item at a time. A non-null floor is the single tell that a first run is mid-descent. When the descent reaches the bottom the floor collapses
    and the mark becomes a normal high-water mark.
  * `notes` (one per survivor): the summary, title, source, folder, item date.
Rules kept from Sentient: never split the note write from the marker write (each item commits both in ONE transaction, so there is no gap for a crash to land in);
a full disk is reported as its own outcome so the run can stop instead of grinding on; every write goes through one collision-safe helper that retries once.
Changed for ArjunOS: notes are DURABLE. Sentient wipes survivor summaries after each cycle because its frontier model rewrites the vault from the pending corpus; here
the knowledge base is assembled deterministically from the stored summaries, so they are kept (and removed by `wipe_everything`). Summaries only: never raw text.
"""
from __future__ import annotations
import json, sqlite3, threading, time
from dataclasses import dataclass, field
from enum import Enum

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bucket_pointer(
  bucket TEXT PRIMARY KEY, mark_order REAL NOT NULL, mark_tie TEXT NOT NULL, floor_order REAL, floor_tie TEXT, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notes(
  item_id TEXT PRIMARY KEY, bucket TEXT NOT NULL, kind TEXT NOT NULL, folder TEXT NOT NULL, source_id TEXT NOT NULL, title TEXT NOT NULL,
  summary TEXT NOT NULL, item_date REAL NOT NULL, is_group INTEGER NOT NULL DEFAULT 0, meta TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_notes_bucket ON notes(bucket);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class CommitOutcome(str, Enum):
    SAVED = "saved"; DISK_FULL = "disk_full"; FAILED = "failed"


@dataclass
class PointerState:
    mark: tuple
    floor: tuple | None = None


@dataclass
class NoteDraft:
    item_id: str; bucket: str; kind: str; folder: str; source_id: str; title: str; summary: str; item_date: float
    is_group: bool = False; meta: dict = field(default_factory=dict)


def scheme(bucket: str) -> str:
    """The only part of a bucket key that may be logged: the full key can carry a phone number, a chat GUID or a file path."""
    return bucket.split(":", 1)[0]


class CycleStore:
    def __init__(self, path=":memory:", clock=time.time):
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._clock = clock
        with self._lock:
            self._db.executescript(_SCHEMA); self._db.commit()

    def close(self) -> None:
        with self._lock: self._db.close()

    # ---- pointers
    def pointer_state(self, bucket: str) -> PointerState | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM bucket_pointer WHERE bucket=?", (bucket,)).fetchone()
        if not r: return None
        return PointerState((r["mark_order"], r["mark_tie"]), (r["floor_order"], r["floor_tie"]) if r["floor_order"] is not None else None)

    def connector_marks(self) -> dict:
        """bucket -> mark, only for buckets with a collapsed (normal) pointer. A query hint for connectors; the run still filters authoritatively."""
        with self._lock:
            rows = self._db.execute("SELECT bucket, mark_order, mark_tie FROM bucket_pointer WHERE floor_order IS NULL").fetchall()
        return {r["bucket"]: (r["mark_order"], r["mark_tie"]) for r in rows}

    # ---- the atomic commits
    def _commit(self, fn) -> CommitOutcome:
        """One transaction; roll back and retry once; a full disk is its own outcome."""
        for attempt in (1, 2):
            with self._lock:
                try:
                    self._db.execute("BEGIN IMMEDIATE")
                    fn(self._db)
                    self._db.commit()
                    return CommitOutcome.SAVED
                except sqlite3.OperationalError as e:
                    self._db.rollback()
                    if "full" in str(e).lower(): return CommitOutcome.DISK_FULL
                    if attempt == 2: return CommitOutcome.FAILED
                except Exception:
                    self._db.rollback()
                    if attempt == 2: return CommitOutcome.FAILED
        return CommitOutcome.FAILED

    @staticmethod
    def _put_note(db, n: NoteDraft, now: float) -> None:
        db.execute("INSERT INTO notes(item_id,bucket,kind,folder,source_id,title,summary,item_date,is_group,meta,created) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                   "ON CONFLICT(item_id) DO UPDATE SET title=excluded.title, summary=excluded.summary, folder=excluded.folder, item_date=excluded.item_date, "
                   "is_group=excluded.is_group, meta=excluded.meta",
                   (n.item_id, n.bucket, n.kind, n.folder, n.source_id, n.title, n.summary, n.item_date, 1 if n.is_group else 0, json.dumps(n.meta), now))

    def advance(self, bucket: str, note: NoteDraft | None, to: tuple) -> CommitOutcome:
        """Everyday mode: record the optional survivor note AND move the mark, in one save."""
        now = self._clock()
        def w(db):
            if note: self._put_note(db, note, now)
            db.execute("INSERT INTO bucket_pointer(bucket,mark_order,mark_tie,floor_order,floor_tie,updated) VALUES(?,?,?,NULL,NULL,?) "
                       "ON CONFLICT(bucket) DO UPDATE SET mark_order=excluded.mark_order, mark_tie=excluded.mark_tie, updated=excluded.updated", (bucket, to[0], to[1], now))
        return self._commit(w)

    def sink_floor(self, bucket: str, note: NoteDraft | None, top: tuple, floor: tuple) -> CommitOutcome:
        """First-run mode: record the note AND lower the floor, in one save. The mark holds the top of the descent."""
        now = self._clock()
        def w(db):
            if note: self._put_note(db, note, now)
            db.execute("INSERT INTO bucket_pointer(bucket,mark_order,mark_tie,floor_order,floor_tie,updated) VALUES(?,?,?,?,?,?) "
                       "ON CONFLICT(bucket) DO UPDATE SET mark_order=excluded.mark_order, mark_tie=excluded.mark_tie, floor_order=excluded.floor_order, "
                       "floor_tie=excluded.floor_tie, updated=excluded.updated", (bucket, top[0], top[1], floor[0], floor[1], now))
        return self._commit(w)

    def add_note(self, note: NoteDraft) -> CommitOutcome:
        """The user kept a skipped item anyway (from the activity log): add its note without moving any pointer."""
        now = self._clock()
        return self._commit(lambda db: self._put_note(db, note, now))

    def collapse_floor(self, bucket: str) -> CommitOutcome:
        """The first run reached the bottom: the floor collapses into the normal high-water mark."""
        return self._commit(lambda db: db.execute("UPDATE bucket_pointer SET floor_order=NULL, floor_tie=NULL WHERE bucket=?", (bucket,)))

    def clear_bucket(self, bucket: str) -> CommitOutcome:
        """An explicit initial reset: forget the pointer and the bucket's notes (everything is summarised again)."""
        def w(db):
            db.execute("DELETE FROM bucket_pointer WHERE bucket=?", (bucket,)); db.execute("DELETE FROM notes WHERE bucket=?", (bucket,))
        return self._commit(w)

    def wipe_everything(self) -> CommitOutcome:
        def w(db):
            db.execute("DELETE FROM bucket_pointer"); db.execute("DELETE FROM notes")
        return self._commit(w)

    # ---- reads
    def notes(self, *, kind: str | None = None) -> list:
        with self._lock:
            rows = self._db.execute("SELECT * FROM notes" + (" WHERE kind=?" if kind else "") + " ORDER BY item_date DESC", (kind,) if kind else ()).fetchall()
        return [NoteDraft(r["item_id"], r["bucket"], r["kind"], r["folder"], r["source_id"], r["title"], r["summary"], r["item_date"], bool(r["is_group"]),
                          json.loads(r["meta"] or "{}")) for r in rows]

    def counts(self) -> dict:
        with self._lock:
            n = self._db.execute("SELECT kind, COUNT(*) FROM notes GROUP BY kind").fetchall()
            b = self._db.execute("SELECT COUNT(*), SUM(floor_order IS NOT NULL) FROM bucket_pointer").fetchone()
        return {"notes": {r[0]: r[1] for r in n}, "buckets": b[0] or 0, "buckets_mid_first_run": int(b[1] or 0)}

    def set_meta(self, k: str, v: str) -> None:
        self._commit(lambda db: db.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v)))

    def get_meta(self, k: str, default: str | None = None) -> str | None:
        with self._lock:
            r = self._db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else default
