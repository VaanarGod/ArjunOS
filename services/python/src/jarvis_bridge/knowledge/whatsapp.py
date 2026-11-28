# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""WhatsApp (desktop) reader: conversation windows from the local ChatStorage.sqlite, only for chats the user opted into.

Ported from Sentient OS `Sources/WhatsAppSource.swift` and `Ingestion/Connectors/ChatConnectors.swift`.
  * the database is WAL-safe COPIED, read and deleted at once (`sqlite_util.wal_safe_copy`); needs Full Disk Access
  * sessions are a WHITELIST of DMs (type 0) and real groups (type 1); broadcast lists, status and community homes are excluded, and so are community
    ANNOUNCEMENT channels (a type-1 session that wears the exact name of a type-4 community home). The NOT IN subquery has an IS NOT NULL guard: one NULL
    in it would silently hide EVERY group (the row-side guard matters too: an unnamed group would otherwise evaluate to NULL and vanish)
  * one bucket per chat, "whatsapp:<jid>"; each window is keyed by its last message Z_PK, newest first; the runner owns the high-water mark
  * names: a validated partner name, else a roll-up of the active members for unnamed groups, else the phone handle, never an opaque LID/JID blob
Changed for ArjunOS: windows come from the shared `chatwindow` module (smaller byte budget for 8k-context local models), and selecting a chat
that no longer exists is an error the user must resolve (it never reads as "an empty chat").
"""
from __future__ import annotations
import time
from datetime import datetime
from pathlib import Path
from .chatwindow import ChatInfo, ChatLimits, ChatMessage, format_window, group_name, windows
from .imessage import ALL_CHATS, APPLE_EPOCH
from .models import Artifact, Bucket, Candidate, Connector
from .sqlite_util import SourceError, run_sql, wal_safe_copy

DEFAULT_DB = Path.home() / "Library" / "Group Containers" / "group.net.whatsapp.WhatsApp.shared" / "ChatStorage.sqlite"

# Sessions worth analysing. Both IS NOT NULL guards are load-bearing (see the module docstring).
SESSION_FILTER = ("s.ZSESSIONTYPE IN (0, 1) AND NOT (s.ZSESSIONTYPE = 1 AND s.ZPARTNERNAME IS NOT NULL AND s.ZPARTNERNAME IN "
                  "(SELECT ZPARTNERNAME FROM ZWACHATSESSION WHERE ZSESSIONTYPE = 4 AND ZPARTNERNAME IS NOT NULL))")


def clean_name(s) -> str | None:
    """A real display name, or None if it is an opaque WhatsApp JID/LID blob (long, UNBROKEN base64-ish token). Multi-word text is always a real name."""
    s = (s or "").strip()
    if not s: return None
    if " " in s: return s
    if "/" in s or len(s) > 24: return None
    return s


def handle(jid: str) -> str:
    return jid.split("@", 1)[0]


def display_name(partner, jid: str, members: list | None) -> str:
    n = clean_name(partner)
    if n: return n
    if jid.endswith("@g.us"): return group_name(members or [])
    if not jid or jid.endswith("@lid"): return "Unknown chat"
    return handle(jid)


class WhatsAppSource(Connector):
    kind = "whatsapp"

    def __init__(self, chat_jids: set | list | None = None, *, db_path: str | Path | None = None, limits: ChatLimits = ChatLimits(), now=time.time):
        self.chat_jids = set(chat_jids) if chat_jids is not None else None      # None / empty = nothing selected: nothing is read
        self.db_path, self.limits, self._now = Path(db_path) if db_path else DEFAULT_DB, limits, now
        self.health: dict = {}
        self.max_tokens = limits.num_ctx

    # -- helpers
    def _floor(self) -> float:
        return self._now() - self.limits.lookback_days * 86_400 - APPLE_EPOCH       # Core Data seconds since 2001

    @staticmethod
    def _date(v) -> datetime:
        return datetime.fromtimestamp(float(v or 0) + APPLE_EPOCH)

    @staticmethod
    def _member_names(db) -> dict:
        """Active group members with usable names, per chat session. Non-throwing by design: names are a nicety, a schema oddity degrades to 'Group chat'."""
        push: dict = {}
        try:
            for r in db.execute("SELECT ZJID, ZPUSHNAME FROM ZWAPROFILEPUSHNAME"):
                if r[0] and r[1]: push[r[0]] = r[1]
            out: dict = {}
            for r in db.execute("SELECT ZCHATSESSION, ZCONTACTNAME, ZFIRSTNAME, ZMEMBERJID FROM ZWAGROUPMEMBER WHERE ZISACTIVE = 1"):
                n = clean_name(r[1]) or clean_name(r[2]) or clean_name(push.get(r[3]) if r[3] else None)
                if n: out.setdefault(r[0], []).append(n)
            return out
        except Exception:
            return {}

    # -- picker rows
    def list_chats(self) -> list:
        """Active chats (text messages within the lookback) for the picker, newest first."""
        with wal_safe_copy(self.db_path) as db:
            members = self._member_names(db)
            rows = run_sql(db, "SELECT s.ZCONTACTJID, s.ZPARTNERNAME, COUNT(m.Z_PK), MAX(m.ZMESSAGEDATE), s.Z_PK FROM ZWAMESSAGE m "
                               "JOIN ZWACHATSESSION s ON m.ZCHATSESSION = s.Z_PK "
                               f"WHERE m.ZTEXT IS NOT NULL AND length(m.ZTEXT) > 0 AND m.ZMESSAGEDATE >= ? AND {SESSION_FILTER} "
                               "GROUP BY s.Z_PK ORDER BY MAX(m.ZMESSAGEDATE) DESC", (self._floor(),)).fetchall()
            out = []
            for r in rows:
                jid = r[0] or ""
                if not jid: continue
                out.append(ChatInfo(jid, display_name(r[1], jid, members.get(r[4])), jid.endswith("@g.us"), int(r[2]), self._date(r[3])))
            return out

    def check(self) -> tuple[bool, str]:
        try:
            with wal_safe_copy(self.db_path) as db:
                n = run_sql(db, "SELECT COUNT(*) FROM ZWAMESSAGE").fetchone()[0]
            return True, f"{n:,} messages in WhatsApp"
        except SourceError as e:
            return False, str(e)

    # -- connector
    def buckets(self, since: dict | None = None) -> list:
        if not self.chat_jids: return []                                # nothing selected: nothing is read
        with wal_safe_copy(self.db_path) as db:
            members = self._member_names(db)
            chats: dict = {}
            for r in run_sql(db, f"SELECT s.Z_PK, s.ZPARTNERNAME, s.ZCONTACTJID FROM ZWACHATSESSION s WHERE {SESSION_FILTER}"):
                jid = r[2] or ""
                chats[r[0]] = {"pk": r[0], "jid": jid, "name": display_name(r[1], jid, members.get(r[0])), "is_group": jid.endswith("@g.us")}
            if ALL_CHATS not in self.chat_jids:
                missing = self.chat_jids - {c["jid"] for c in chats.values()}
                if missing: raise SourceError("selection", "Some selected WhatsApp conversations are no longer available. Review the selected chats, then try again.")
            analyzed = [c["pk"] for c in chats.values() if ALL_CHATS in self.chat_jids or c["jid"] in self.chat_jids]
            if not analyzed: return []
            ids = ",".join(str(int(i)) for i in sorted(analyzed))
            rows = run_sql(db, "SELECT m.Z_PK, m.ZMESSAGEDATE, m.ZISFROMME, m.ZTEXT, m.ZPUSHNAME, m.ZCHATSESSION, gm.ZCONTACTNAME, gm.ZFIRSTNAME "
                               "FROM (SELECT * FROM ZWAMESSAGE WHERE ZTEXT IS NOT NULL AND length(ZTEXT) > 0 AND ZMESSAGEDATE >= ? "
                               f"AND ZCHATSESSION IN ({ids}) ORDER BY ZMESSAGEDATE DESC LIMIT ?) m "
                               "LEFT JOIN ZWAGROUPMEMBER gm ON m.ZGROUPMEMBER = gm.Z_PK ORDER BY m.ZCHATSESSION, m.Z_PK",
                           (self._floor(), self.limits.max_messages)).fetchall()
            by_chat: dict = {}
            for r in rows:
                c = chats.get(r[5])
                if not c: continue
                me = r[2] == 1
                if me: sender = "Me"
                elif c["is_group"]: sender = clean_name(r[4]) or clean_name(r[6]) or clean_name(r[7]) or "a group member"      # a LID blob must NEVER reach a summary
                else: sender = c["name"]
                by_chat.setdefault(r[5], []).append(ChatMessage(r[0], self._date(r[1]), sender, me, (r[3] or "")[: self.limits.max_message_chars]))
        out = []
        for pk, msgs in by_chat.items():
            c = chats[pk]
            items = []
            for win in windows(msgs, self.limits):
                if not win: continue
                cand = Candidate(f"whatsapp:c{pk}:{win[0].id}-{win[-1].id}", "whatsapp", win[-1].date.timestamp(),
                                 {"folder": c["name"], "name": c["name"], "displayPath": f"WhatsApp · {c['name']}", "isGroup": "1" if c["is_group"] else "0",
                                  "msgCount": str(len(win)), "windowText": format_window(c["name"], c["is_group"], win), "chatGuid": c["jid"]})
                items.append(((float(win[-1].id), ""), cand))
            if items: out.append(Bucket(f"whatsapp:{c['jid']}", sorted(items, key=lambda t: t[0], reverse=True)))
        return out

    def load(self, cand: Candidate) -> Artifact:
        return Artifact(cand, cand.metadata.get("windowText", ""))
