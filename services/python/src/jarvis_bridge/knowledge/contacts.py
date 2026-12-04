# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""Raw iMessage handles ('+14155551234', 'friend@icloud.com') -> contact display names.

Ported from Sentient OS `Sources/AddressBookNames.swift`. chat.db stores no names, and the Contacts framework would add a new permission prompt;
Full Disk Access already covers the AddressBook SQLite stores, so they are read like every other database (WAL-safe copy, read, delete).
Matching: emails compare lowercased; phones compare on a LAST-10-DIGIT suffix, because chat.db holds E.164 while AddressBook holds whatever the user typed.
"""
from __future__ import annotations
from pathlib import Path
from .sqlite_util import SourceError, wal_safe_copy


def key_for(handle: str) -> str:
    t = (handle or "").strip()
    if "@" in t: return t.lower()
    digits = "".join(c for c in t if c.isdigit())
    return digits[-10:]


def resolve(handle: str, names: dict) -> str | None:
    return names.get(key_for(handle))


def _merge(store: Path, into: dict) -> None:
    try:
        with wal_safe_copy(store) as db:
            person = {}
            for r in db.execute("SELECT Z_PK, ZFIRSTNAME, ZLASTNAME, ZORGANIZATION, ZNICKNAME FROM ZABCDRECORD"):
                full = " ".join(x for x in (r[1], r[2]) if x).strip()
                name = full or r[3] or r[4] or ""
                if name: person[r[0]] = name
            for owner, number in db.execute("SELECT ZOWNER, ZFULLNUMBER FROM ZABCDPHONENUMBER"):
                k = key_for(number or "")
                if owner in person and k and k not in into: into[k] = person[owner]
            for owner, addr in db.execute("SELECT ZOWNER, ZADDRESS FROM ZABCDEMAILADDRESS"):
                k = key_for(addr or "")
                if owner in person and k and k not in into: into[k] = person[owner]
    except (SourceError, Exception):
        return                                                         # best effort: an unreadable store contributes nothing


def load_map(root: str | Path | None = None) -> dict:
    """One pass over every AddressBook store on this Mac (the root store plus one per synced account) -> {key: name}."""
    ab = Path(root) if root else Path.home() / "Library" / "Application Support" / "AddressBook"
    stores = [ab / "AddressBook-v22.abcddb"]
    try:                                                               # macOS may block the folder (no Full Disk Access): names are optional
        src = ab / "Sources"
        if src.is_dir():
            stores += [p / "AddressBook-v22.abcddb" for p in sorted(src.iterdir()) if p.is_dir()]
    except OSError:
        pass
    names: dict = {}
    for s in stores:
        try:
            if s.exists(): _merge(s, names)
        except OSError:
            continue
    return names
