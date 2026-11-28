# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""Apple Notes reader: one note = one item, from the local NoteStore.sqlite.

Ported from Sentient OS `Sources/NotesSource.swift` and `Ingestion/Connectors/NotesConnector.swift`.
  * the note body is DOUBLE-wrapped: gzip outside, protobuf inside. gunzip, then walk the protobuf wire format down fields 2 -> 3 -> 2. This is deliberately
    NOT a schema-aware protobuf parser, and it is fail-closed: anything undecodable is skipped, never fed garbled to the model
  * locked (ZISPASSWORDPROTECTED) and deleted (ZMARKEDFORDELETION) notes are skipped in SQL; their bodies are never even selected
  * one bucket, "notes"; each note is keyed on its CREATION date, so editing a note does NOT get it re-summarised
  * the newest 1,000 notes are listed, each body capped at 8,000 characters; the database is WAL-safe copied, read and deleted at once (Full Disk Access)
Changed for ArjunOS: the creation-date column is chosen from the columns this database actually has (Apple renamed it across macOS versions), so an older or
newer layout reads instead of failing outright. A decode collapse (under 50% of 30 or more downloaded notes) sets `health["decode_degraded"]` so a macOS format change is visible.
"""
from __future__ import annotations
import time, zlib
from datetime import datetime
from pathlib import Path
from .imessage import APPLE_EPOCH
from .models import Artifact, Bucket, Candidate, Connector
from .sqlite_util import SourceError, run_sql, wal_safe_copy

DEFAULT_DB = Path.home() / "Library" / "Group Containers" / "group.com.apple.notes" / "NoteStore.sqlite"
MAX_NOTES = 1_000
MAX_CONTENT_CHARS = 8_000
MAX_BLOB_BYTES = 8 * 1024 * 1024          # a note body larger than this is not a note: skip it rather than inflate it
_DATE_COLUMNS = ("ZCREATIONDATE3", "ZCREATIONDATE2", "ZCREATIONDATE1", "ZCREATIONDATE")


# ---------------------------------------------------------------- body decoding
def _first_message(buf: bytes, want: int) -> bytes | None:
    """The first length-delimited occurrence of field `want` in a protobuf message: varints + length-delimited, fixed32/64 skipped, groups/unknown -> None."""
    i, n = 0, len(buf)

    def varint():
        nonlocal i
        value = shift = 0
        while i < n and shift <= 63:
            b = buf[i]; i += 1
            if shift == 63 and b > 1: return None
            value |= (b & 0x7F) << shift; shift += 7
            if not b & 0x80: return value
        return None

    while i < n:
        key = varint()
        if key is None: return None
        field, wire = key >> 3, key & 7
        if wire == 0:
            if varint() is None: return None
        elif wire == 1:
            if i + 8 > n: return None
            i += 8
        elif wire == 2:
            length = varint()
            if length is None or length > n - i: return None
            if field == want: return buf[i:i + length]
            i += length
        elif wire == 5:
            if i + 4 > n: return None
            i += 4
        else:
            return None
    return None


def decode_body(zdata: bytes) -> str | None:
    """ZICNOTEDATA.ZDATA -> the note's plain text, or None when it cannot be decoded (the note is skipped)."""
    if not zdata or len(zdata) <= 18 or zdata[:3] != b"\x1f\x8b\x08": return None
    try:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = d.decompress(zdata, MAX_BLOB_BYTES)
        if d.unconsumed_tail: return None                       # would inflate past the cap
    except zlib.error:
        return None
    doc = _first_message(raw, 2)
    note = _first_message(doc, 3) if doc is not None else None
    text = _first_message(note, 2) if note is not None else None
    if text is None: return None
    try: return text.decode("utf-8")
    except UnicodeDecodeError: return None


class NotesSource(Connector):
    kind = "note"

    def __init__(self, *, db_path: str | Path | None = None, max_notes: int = MAX_NOTES, now=time.time):
        self.db_path, self.max_notes, self._now = Path(db_path) if db_path else DEFAULT_DB, max_notes, now
        self.health: dict = {}
        self.max_tokens = 4096

    def check(self) -> tuple[bool, str]:
        try:
            with wal_safe_copy(self.db_path) as db:
                n = run_sql(db, "SELECT COUNT(*) FROM ZICNOTEDATA").fetchone()[0]
            return True, f"{n:,} notes in Apple Notes"
        except SourceError as e:
            return False, str(e)

    def eligible(self) -> list:
        with wal_safe_copy(self.db_path) as db:
            cols = {r[1] for r in db.execute("PRAGMA table_info(ZICCLOUDSYNCINGOBJECT)")}
            have = [c for c in _DATE_COLUMNS if c in cols]
            if not have: raise SourceError("schema", "The Notes database layout is not what ArjunOS expects (no creation-date column). Apple may have changed the format.")
            folders: dict = {}
            try:
                for r in db.execute("SELECT Z_PK, ZTITLE2 FROM ZICCLOUDSYNCINGOBJECT WHERE ZTITLE2 IS NOT NULL"): folders[r[0]] = r[1]
            except Exception:
                folders = {}                                    # folder names are a nicety
            created = f"COALESCE({', '.join('o.' + c for c in have)})" if len(have) > 1 else f"o.{have[0]}"      # SQLite rejects a one-argument COALESCE"
            rows = run_sql(db, f"SELECT o.ZIDENTIFIER, o.ZTITLE1, {created} AS created, o.ZFOLDER, d.ZDATA FROM ZICCLOUDSYNCINGOBJECT o "
                               "JOIN ZICNOTEDATA d ON o.ZNOTEDATA = d.Z_PK WHERE o.ZISPASSWORDPROTECTED IS NOT 1 AND o.ZMARKEDFORDELETION IS NOT 1 "
                               "ORDER BY created DESC LIMIT ?", (int(self.max_notes),)).fetchall()
            scanned = blob_null = decode_fail = 0
            out = []
            for r in rows:
                scanned += 1
                ident = r[0]
                if not ident: continue
                if r[4] is None: blob_null += 1; continue        # an iCloud note that was never downloaded
                text = decode_body(bytes(r[4]))
                if text is None: decode_fail += 1; continue      # a real decode error
                body = text.strip()
                if not body: continue                            # attachment-only / blank
                title = (r[1] or "").strip() or body[:40]
                folder = folders.get(r[3]) or "Notes"
                ts = float(r[2] or 0) + APPLE_EPOCH
                meta = {"folder": folder, "name": title, "displayPath": f"Apple Notes · {folder} · {title}",
                        "created": datetime.fromtimestamp(ts).strftime("%b %d, %Y"), "noteText": body[:MAX_CONTENT_CHARS]}
                out.append(((ts, str(ident)), Candidate(f"notes:{ident}", "note", ts, meta)))
        attempts = scanned - blob_null
        self.health = {"decode_attempts": attempts, "decode_success": attempts - decode_fail,
                       "decode_degraded": attempts >= 30 and (attempts - decode_fail) * 100 // attempts < 50,
                       "warning": "Many Apple Notes could not be decoded. Apple may have changed the Notes format; results from Notes may be incomplete."}
        return out

    def buckets(self, since: dict | None = None) -> list:
        items = self.eligible()
        return [Bucket("notes", sorted(items, key=lambda t: t[0], reverse=True))] if items else []

    def load(self, cand: Candidate) -> Artifact:
        return Artifact(cand, cand.metadata.get("noteText", ""))
