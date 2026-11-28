# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""The iMessage reader: ~/Library/Messages/chat.db.

Ported from Sentient OS `Sources/iMessageSource.swift` + `MessageBody.swift`. Same shape: WAL-safe COPY -> EXTRACT -> DELETE, conversation windows, opt-in per chat
(chat GUIDs), group vs DM routed to the matching triage prompt. Rules carried over:
  * ~99% of modern rows have text = NULL; the body is an Apple typedstream blob in attributedBody. The decoder is a small heuristic (find the NSString /
    NSMutableString marker, skip 5 bytes, 1-byte length or 0x81 + 2 bytes little-endian, UTF-8), deliberately not a full parser (99.97% of 12,017 real messages).
  * tapbacks (associated_message_type != 0) and system items (item_type != 0) are dropped in SQL, or every window fills with "Loved ..." noise.
  * chats Messages itself hides are dropped: is_filtered is a category code (0 known sender, 1 unknown sender, 2 spam, 3+ the iOS SMS-filter chats that iCloud
    syncs into chat.db but no Mac UI shows), so only is_filtered <= 1 and is_blackholed = 0 survive.
  * chat.style 43 = group, 45 = DM; handles resolve through AddressBook names; unnamed groups are named from their members.
  * limits: the last 90 days and the newest 100,000 messages, whichever cuts first.
Changed for ArjunOS: columns that older macOS lacks are checked instead of assumed; the decoder reports its success rate as data (Sentient sends a Sentry event) so
the runner can warn when Apple changes the format; a chat selection of ["*"] means "every chat" and must be set explicitly (nothing is read by default).
"""
from __future__ import annotations
import time
from datetime import datetime
from pathlib import Path
from . import contacts as AB
from .chatwindow import ChatInfo, ChatLimits, ChatMessage, format_window, group_name, windows
from .sqlite_util import SourceError, run_sql, wal_safe_copy
from .models import Artifact, Bucket, Candidate, Connector

APPLE_EPOCH = 978_307_200
DEFAULT_DB = Path.home() / "Library" / "Messages" / "chat.db"
ALL_CHATS = "*"


def typedstream_text(blob: bytes | None) -> str | None:
    """Extract the body from an attributedBody typedstream blob (see module docstring). None = not decodable (attachment-only rows)."""
    if not blob: return None
    i = blob.find(b"NSString")
    if i < 0: i = blob.find(b"NSMutableString"); end = i + len(b"NSMutableString") if i >= 0 else -1
    else: end = i + len(b"NSString")
    if i < 0: return None
    p = end + 5                                           # the 5-byte preamble after the class name
    if p >= len(blob): return None
    n = blob[p]
    if blob[p] == 0x81:
        if p + 2 >= len(blob): return None
        n = blob[p + 1] | (blob[p + 2] << 8); p += 3      # 2-byte little-endian
    else:
        p += 1
    if n <= 0 or p + n > len(blob): return None
    try: return blob[p:p + n].decode("utf-8")
    except UnicodeDecodeError: return None


class IMessageSource(Connector):
    kind = "imessage"

    def __init__(self, chat_guids: set | list | None = None, *, db_path: str | Path | None = None, limits: ChatLimits = ChatLimits(),
                 contacts_root: str | Path | None = None, now=time.time):
        self.chat_guids = set(chat_guids) if chat_guids is not None else None       # None = nothing selected yet (see ALL_CHATS)
        self.db_path, self.limits, self.contacts_root, self._now = Path(db_path) if db_path else DEFAULT_DB, limits, contacts_root, now
        self.health: dict = {}
        self.max_tokens = limits.num_ctx

    # -- helpers
    def _floor_value(self, db) -> int:
        top = run_sql(db, "SELECT MAX(date) FROM message").fetchone()[0]
        ns = bool(top and abs(top) > 10 ** 12)
        self._ns = ns
        secs = self._now() - self.limits.lookback_days * 86_400 - APPLE_EPOCH
        return int(secs * (1e9 if ns else 1))

    def _date(self, v: int) -> datetime:
        return datetime.fromtimestamp((v / 1e9 if self._ns else float(v)) + APPLE_EPOCH)

    @staticmethod
    def _cols(db, table: str) -> set:
        return {r[1] for r in db.execute(f"PRAGMA table_info({table})")}

    def _message_filter(self, mcols: set, p: str = "") -> str:
        """Real conversation text only: no tapbacks, no system items, and a body in one of the two columns. `p` prefixes columns (e.g. "m.")."""
        parts = []
        if "associated_message_type" in mcols: parts.append(f"IFNULL({p}associated_message_type,0) = 0")
        if "item_type" in mcols: parts.append(f"IFNULL({p}item_type,0) = 0")
        body = f"({p}text IS NOT NULL AND length({p}text) > 0)" + (f" OR {p}attributedBody IS NOT NULL" if "attributedBody" in mcols else "")
        parts.append(f"({body})")
        return " AND ".join(parts)

    def _chats(self, db, names: dict) -> dict:
        """All chats Messages itself shows, by ROWID, with resolved names: explicit display_name, contact name for the DM partner,
        member roll-up for unnamed groups, else the raw identifier."""
        members: dict = {}
        for r in run_sql(db, "SELECT chj.chat_id, h.id FROM chat_handle_join chj JOIN handle h ON h.ROWID = chj.handle_id"):
            if r[1]: members.setdefault(r[0], []).append(r[1])
        ccols = self._cols(db, "chat")
        where = []
        if "is_filtered" in ccols: where.append("COALESCE(is_filtered,0) <= 1")
        if "is_blackholed" in ccols: where.append("COALESCE(is_blackholed,0) = 0")
        sql = "SELECT ROWID, guid, style, display_name, chat_identifier FROM chat" + (" WHERE " + " AND ".join(where) if where else "")
        out: dict = {}
        for r in run_sql(db, sql):
            guid = r["guid"]
            if not guid: continue
            is_group = r["style"] == 43
            explicit = (r["display_name"] or "").strip()
            ident = r["chat_identifier"] or guid
            saved = True
            if explicit: name = explicit
            elif is_group: name = group_name([AB.resolve(h, names) or h for h in members.get(r["ROWID"], [])])
            else:
                c = AB.resolve(ident, names); name = c or ident; saved = c is not None
            out[r["ROWID"]] = {"rowid": r["ROWID"], "guid": guid, "name": name, "is_group": is_group, "saved": saved}
        return out

    # -- picker rows
    def list_chats(self) -> list:
        """Active chats (analyzable messages within the lookback) for the picker, newest first."""
        names = AB.load_map(self.contacts_root)
        with wal_safe_copy(self.db_path) as db:
            chats = self._chats(db, names)
            mf = self._message_filter(self._cols(db, "message"), "m.")
            floor = self._floor_value(db)
            rows = run_sql(db, f"SELECT cmj.chat_id, COUNT(m.ROWID), MAX(m.date) FROM message m JOIN chat_message_join cmj ON cmj.message_id = m.ROWID "
                               f"WHERE m.date >= ? AND {mf} GROUP BY cmj.chat_id ORDER BY MAX(m.date) DESC", (floor,)).fetchall()
            out = []
            for r in rows:
                c = chats.get(r[0])
                if c: out.append(ChatInfo(c["guid"], c["name"], c["is_group"], int(r[1]), self._date(r[2]), c["saved"]))
            return out

    def check(self) -> tuple[bool, str]:
        try:
            with wal_safe_copy(self.db_path) as db:
                n = run_sql(db, "SELECT COUNT(*) FROM message").fetchone()[0]
            return True, f"{n:,} messages in Messages"
        except SourceError as e:
            return False, str(e)

    # -- connector
    def buckets(self, since: dict | None = None) -> list:
        if not self.chat_guids: return []                               # nothing selected: nothing is read
        names = AB.load_map(self.contacts_root)
        with wal_safe_copy(self.db_path) as db:
            chats = self._chats(db, names)
            if ALL_CHATS not in self.chat_guids:
                missing = self.chat_guids - {c["guid"] for c in chats.values()}
                if missing: raise SourceError("selection", "Some selected conversations are no longer available. Review the selected chats, then try again.")
            analyzed = [c["rowid"] for c in chats.values() if ALL_CHATS in self.chat_guids or c["guid"] in self.chat_guids]
            if not analyzed: return []
            mcols = self._cols(db, "message")
            mf = self._message_filter(mcols)
            floor = self._floor_value(db)
            has_body = "attributedBody" in mcols
            ids = ",".join(str(int(i)) for i in sorted(analyzed))
            sub_cols = "message.ROWID, date, is_from_me, text, " + ("attributedBody" if has_body else "NULL AS attributedBody") + ", handle_id, cmj.chat_id"
            rows = run_sql(db, f"SELECT m.ROWID, m.date, m.is_from_me, m.text, m.attributedBody, m.chat_id, h.id FROM "
                               f"(SELECT {sub_cols} FROM message JOIN chat_message_join cmj ON cmj.message_id = message.ROWID "
                               f"WHERE date >= ? AND {mf} AND cmj.chat_id IN ({ids}) ORDER BY date DESC LIMIT ?) m "
                               "LEFT JOIN handle h ON h.ROWID = m.handle_id ORDER BY m.chat_id, m.ROWID",
                           (floor, self.limits.max_messages)).fetchall()
            by_chat: dict = {}
            attempts = success = 0
            for r in rows:
                c = chats.get(r["chat_id"])
                if not c: continue
                body = r["text"] if r["text"] else None
                if body is None and r["attributedBody"]:
                    attempts += 1
                    body = typedstream_text(r["attributedBody"])
                    if body and body.strip(): success += 1
                if not body or not body.strip(): continue
                me = r["is_from_me"] == 1
                sender = "Me" if me else ((AB.resolve(r[6] or "", names) or r[6] or "") if c["is_group"] else c["name"])
                by_chat.setdefault(r["chat_id"], []).append(ChatMessage(r["ROWID"], self._date(r["date"]), sender, me,
                                                                         body[: self.limits.max_message_chars]))
        # the Apple-typedstream-change tripwire: a healthy decoder is ~99.97%; a collapse under 50% (with a real sample) means Apple changed the format
        self.health = {"decode_attempts": attempts, "decode_success": success,
                       "decode_degraded": attempts >= 50 and success * 100 // attempts < 50}
        out = []
        for rowid, msgs in by_chat.items():
            c = chats[rowid]
            items = []
            for win in windows(msgs, self.limits):
                if not win: continue
                text = format_window(c["name"], c["is_group"], win)
                cand = Candidate(f"imessage:c{rowid}:{win[0].id}-{win[-1].id}", "imessage", win[-1].date.timestamp(),
                                 {"folder": c["name"], "name": c["name"], "displayPath": f"iMessage · {c['name']}", "isGroup": "1" if c["is_group"] else "0",
                                  "msgCount": str(len(win)), "windowText": text, "chatGuid": c["guid"]})
                items.append(((float(win[-1].id), ""), cand))
            if items: out.append(Bucket(f"imessage:{c['guid']}", sorted(items, key=lambda t: t[0], reverse=True)))
        return out

    def load(self, cand: Candidate) -> Artifact:
        return Artifact(cand, cand.metadata.get("windowText", ""))
