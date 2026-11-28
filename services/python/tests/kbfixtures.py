"""Synthetic stand-ins for the Messages and AddressBook databases and for a Documents folder. They follow Apple's table and column names,
but they are fixtures written for these tests: they are NOT real Messages data, so decoding of real attributedBody blobs is only
exercised against a blob laid out the way Sentient OS documents it (see test_knowledge_sources.py)."""
import os, sqlite3, time
from pathlib import Path

NOW = 1_790_000_000.0                      # a fixed "today" for the readers
APPLE = 978_307_200


def tstream(text: str, mutable: bool = False) -> bytes:
    """An attributedBody typedstream blob: ...NSString <01 94 84 01 2b> <length> <utf-8> <trailing attribute bytes>."""
    b = text.encode()
    cls = b"NSMutableString" if mutable else b"NSString"
    pre = b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84" + bytes([len(cls)]) + cls + b"\x01\x94\x84\x01+"
    ln = bytes([len(b)]) if len(b) < 0x80 else b"\x81" + len(b).to_bytes(2, "little")
    return pre + ln + b + b"\x86\x84\x02iI\x01" + bytes([min(len(b), 127)]) + b"\x92\x84\x84\x84\x0cNSDictionary\x00\x94\x84\x01i\x01\x92\x84\x96\x96\x1d__kIMMessagePartAttributeName\x86\x86\x86"


def make_chat_db(path, *, wal=False):
    db = sqlite3.connect(str(path))
    if wal: db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
    CREATE TABLE message(ROWID INTEGER PRIMARY KEY AUTOINCREMENT, guid TEXT, text TEXT, attributedBody BLOB, handle_id INTEGER DEFAULT 0, date INTEGER,
                         is_from_me INTEGER DEFAULT 0, associated_message_type INTEGER DEFAULT 0, item_type INTEGER DEFAULT 0);
    CREATE TABLE handle(ROWID INTEGER PRIMARY KEY, id TEXT);
    CREATE TABLE chat(ROWID INTEGER PRIMARY KEY, guid TEXT, style INTEGER, display_name TEXT, chat_identifier TEXT, is_filtered INTEGER DEFAULT 0, is_blackholed INTEGER DEFAULT 0);
    CREATE TABLE chat_message_join(chat_id INTEGER, message_id INTEGER);
    CREATE TABLE chat_handle_join(chat_id INTEGER, handle_id INTEGER);""")
    db.commit()
    return db


def add_chat(db, rowid, guid, style, ident, name=None, filtered=0, members=()):
    db.execute("INSERT INTO chat(ROWID,guid,style,display_name,chat_identifier,is_filtered) VALUES(?,?,?,?,?,?)", (rowid, guid, style, name, ident, filtered))
    for h in members: db.execute("INSERT INTO chat_handle_join VALUES(?,?)", (rowid, h))
    db.commit()


def add_msg(db, chat, *, text=None, body=None, me=False, handle=0, days_ago=1.0, atype=0, itype=0, ts=None):
    t = ts if ts is not None else NOW - days_ago * 86400
    cur = db.execute("INSERT INTO message(text,attributedBody,handle_id,date,is_from_me,associated_message_type,item_type) VALUES(?,?,?,?,?,?,?)",
                     (text, body, handle, int((t - APPLE) * 1e9), 1 if me else 0, atype, itype))
    db.execute("INSERT INTO chat_message_join VALUES(?,?)", (chat, cur.lastrowid)); db.commit()
    return cur.lastrowid


def scenario(tmp: Path, *, wal=False):
    """chat 1: DM with Dana (saved contact)   chat 2: unnamed group (Dana + Sam)   chat 3: spam-filtered short code   chat 4: DM with an unsaved address"""
    db = make_chat_db(tmp / "chat.db", wal=wal)
    for rid, h in ((1, "+14155551234"), (2, "stranger@example.com"), (3, "+14155559999"), (4, "12345")): db.execute("INSERT INTO handle VALUES(?,?)", (rid, h))
    add_chat(db, 1, "iMessage;-;+14155551234", 45, "+14155551234")
    add_chat(db, 2, "iMessage;+;chat777", 43, "chat777", members=(1, 3))
    add_chat(db, 3, "SMS;-;12345", 45, "12345", filtered=2)
    add_chat(db, 4, "iMessage;-;stranger@example.com", 45, "stranger@example.com")
    add_msg(db, 1, text="Are you free Sunday? I'm moving to Austin in June.", handle=1, days_ago=5)
    add_msg(db, 1, text="Yes! I signed the lease on the new place, moving in the 15th.", me=True, days_ago=4.9)
    add_msg(db, 1, body=tstream("That is great news, I will bring boxes on the 15th"), handle=1, days_ago=4.8)      # text NULL: the body lives in attributedBody
    add_msg(db, 1, text="Loved “great news”", handle=1, days_ago=4.7, atype=2000)                                   # tapback: dropped
    add_msg(db, 1, text="Dana named the group", handle=1, days_ago=4.6, itype=1)                                     # system item: dropped
    add_msg(db, 1, text="", days_ago=4.5)                                                                           # attachment only: no body
    add_msg(db, 1, text="Old message from long ago", handle=1, days_ago=200)                                        # outside the 90 day lookback
    add_msg(db, 2, text="I run a beekeeping co-op, ask me anything", handle=3, days_ago=3)
    add_msg(db, 2, text="How did you get started?", me=True, days_ago=2.9)
    add_msg(db, 3, text="Your code is 123456", handle=4, days_ago=1)
    add_msg(db, 4, text="Hey, it's the landlord. Rent is due Friday.", handle=2, days_ago=2)
    db.commit()
    return db


def make_addressbook(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(root / "AddressBook-v22.abcddb"))
    db.executescript("""CREATE TABLE ZABCDRECORD(Z_PK INTEGER PRIMARY KEY, ZFIRSTNAME TEXT, ZLASTNAME TEXT, ZORGANIZATION TEXT, ZNICKNAME TEXT);
    CREATE TABLE ZABCDPHONENUMBER(ZOWNER INTEGER, ZFULLNUMBER TEXT); CREATE TABLE ZABCDEMAILADDRESS(ZOWNER INTEGER, ZADDRESS TEXT);""")
    db.execute("INSERT INTO ZABCDRECORD VALUES(1,'Dana','Reyes',NULL,NULL)")
    db.execute("INSERT INTO ZABCDRECORD VALUES(2,NULL,NULL,'Capitol Hill Realty',NULL)")
    db.execute("INSERT INTO ZABCDRECORD VALUES(3,'Sam',NULL,NULL,NULL)")
    db.execute("INSERT INTO ZABCDPHONENUMBER VALUES(1,'(415) 555-1234')")           # typed by hand; chat.db holds +14155551234
    db.execute("INSERT INTO ZABCDPHONENUMBER VALUES(3,'415-555-9999')")
    db.execute("INSERT INTO ZABCDEMAILADDRESS VALUES(2,'Stranger@Example.com')")
    db.commit(); db.close()
    return root


def make_docs(home: Path):
    """A Documents folder with things that must be kept and things the free rules must drop. Returns the Documents path."""
    d = home / "Documents"
    def w(rel, text="x" * 200):
        p = d / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text); return p
    w("Taxes/2025 return notes.md", "# 2025 return\nFiled in March. Accountant is Priya.")
    w("Taxes/receipt-hvac.txt", "HVAC repair receipt, paid in full.")
    w("Journal/trip ideas.md", "Kyoto in April, then Osaka.")
    w("README.md", "boilerplate"); w("Taxes/LICENSE.txt", "mit"); w("Taxes/~$lock.docx", "tmp")           # per-file rejects
    w("Taxes/empty.txt", "")                                                                            # empty file
    w(".hidden/secret.md"); w("Taxes/.dotfile.md")                                                      # hidden
    w("app/package.json", "{}"); w("app/notes.md", "inside a code project")                              # manifest: whole folder pruned
    w("repo/.git/HEAD", "ref"); w("repo/todo.md", "inside a git repo")                                   # .git: pruned
    w("node_modules/pkg/readme.md", "dep"); w("build/out.txt", "build")                                  # dependency / build names
    for i in range(120): w(f"frames/frame_{i:04d}.txt", "pixels")                                       # dataset: >=100 files, one extension, machine names
    w("vault/.obsidian/app.json", "{}"); w("vault/.git/HEAD", "ref"); w("vault/ideas.md", "obsidian vault note")   # an Obsidian vault is always kept
    w("a/b/c/d/too deep.md", "depth 4")                                                                  # beyond depth 3
    w("Taxes/photo.png", "png"); w("Taxes/data.csv", "a,b")                                              # extensions not allowed
    return d
