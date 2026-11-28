"""Apple Notes and WhatsApp knowledge sources, through the real readers, the real runner and the real service.
Synthetic databases that follow each app's schema (never a real user's data). A scripted local model stands in for Ollama."""
import glob, gzip, json, re, sqlite3, tempfile, time
from pathlib import Path
from types import SimpleNamespace
import pytest
from jarvis_bridge.knowledge import notes as N, whatsapp as W, kbvault as KB
from jarvis_bridge.knowledge.chatwindow import ChatLimits
from jarvis_bridge.knowledge.imessage import APPLE_EPOCH
from jarvis_bridge.knowledge.service import KnowledgeService
from jarvis_bridge.knowledge.sqlite_util import SourceError
from jarvis_bridge.settings import SettingsStore

NOW = 1_790_000_000.0
DAY = 86_400


# ---------------------------------------------------------------- builders
def varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F; n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n: return bytes(out)


def ld(field: int, payload: bytes) -> bytes:
    return varint(field << 3 | 2) + varint(len(payload)) + payload


def note_blob(text: str, *, extra_before: bytes = b"") -> bytes:
    """gzip( protobuf{ 2: { 3: { 2: text } } } ), the way Notes stores a body."""
    inner = extra_before + ld(2, text.encode("utf-8"))
    return gzip.compress(ld(2, ld(3, inner)))


def cd(unix: float) -> float: return unix - APPLE_EPOCH                    # unix seconds -> Core Data seconds


def make_notes_db(path, *, date_cols=("ZCREATIONDATE3",)):
    db = sqlite3.connect(path)
    cols = "".join(f", {c} REAL" for c in date_cols)
    db.execute(f"CREATE TABLE ZICCLOUDSYNCINGOBJECT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER TEXT, ZTITLE1 TEXT, ZTITLE2 TEXT, ZFOLDER INTEGER, ZNOTEDATA INTEGER, "
               f"ZISPASSWORDPROTECTED INTEGER, ZMARKEDFORDELETION INTEGER{cols})")
    db.execute("CREATE TABLE ZICNOTEDATA (Z_PK INTEGER PRIMARY KEY, ZDATA BLOB)")
    return db


def add_folder(db, pk, name): db.execute("INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZTITLE2) VALUES (?,?)", (pk, name))


def add_note(db, pk, ident, title, body, *, days_ago=1.0, folder=None, locked=0, deleted=0, blob="auto", col="ZCREATIONDATE3"):
    data = note_blob(body) if blob == "auto" else blob
    db.execute("INSERT INTO ZICNOTEDATA (Z_PK, ZDATA) VALUES (?,?)", (pk, data))
    db.execute(f"INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZIDENTIFIER, ZTITLE1, ZFOLDER, ZNOTEDATA, ZISPASSWORDPROTECTED, ZMARKEDFORDELETION, {col}) VALUES (?,?,?,?,?,?,?,?)",
               (100 + pk, ident, title, folder, pk, locked, deleted, cd(NOW - days_ago * DAY)))


def make_wa_db(path):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZSESSIONTYPE INTEGER, ZPARTNERNAME TEXT, ZCONTACTJID TEXT)")
    db.execute("CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZMESSAGEDATE REAL, ZISFROMME INTEGER, ZTEXT TEXT, ZPUSHNAME TEXT, ZCHATSESSION INTEGER, ZGROUPMEMBER INTEGER)")
    db.execute("CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZCONTACTNAME TEXT, ZFIRSTNAME TEXT, ZMEMBERJID TEXT, ZISACTIVE INTEGER)")
    db.execute("CREATE TABLE ZWAPROFILEPUSHNAME (ZJID TEXT, ZPUSHNAME TEXT)")
    return db


def add_session(db, pk, typ, name, jid): db.execute("INSERT INTO ZWACHATSESSION VALUES (?,?,?,?)", (pk, typ, name, jid))


def add_wa_msg(db, pk, chat, text, *, me=False, days_ago=1.0, push=None, member=None):
    db.execute("INSERT INTO ZWAMESSAGE VALUES (?,?,?,?,?,?,?)", (pk, cd(NOW - days_ago * DAY + pk), 1 if me else 0, text, push, chat, member))


def wa_scenario(path):
    db = make_wa_db(path)
    add_session(db, 1, 0, "Maya Patel", "14155550101@s.whatsapp.net")                  # a DM
    add_session(db, 2, 1, "Climbing Crew", "120363001@g.us")                           # a real group
    add_session(db, 3, 1, None, "120363002@g.us")                                      # an UNNAMED group (NULL partner name: the NULL-guard trap)
    add_session(db, 4, 2, "Broadcast list", "status@broadcast")                        # broadcast: excluded
    add_session(db, 5, 3, "Status", "status2@broadcast")                               # status: excluded
    add_session(db, 6, 4, "Neighbourhood", "120363003@g.us")                           # community HOME: excluded
    add_session(db, 7, 1, "Neighbourhood", "120363004@g.us")                           # community ANNOUNCEMENTS (name-twin of the type-4 home): excluded
    add_session(db, 8, 0, "CIW9/tAGIAxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx", "99887766@lid")  # a DM whose "name" is an opaque LID blob
    add_session(db, 9, 4, None, "120363005@g.us")                                       # a community home with NO name: one NULL in the NOT IN subquery would hide EVERY group
    for i, (jid, nm, act) in enumerate([("a@s.whatsapp.net", "Sam Lee", 1), ("b@s.whatsapp.net", "", 1), ("c@s.whatsapp.net", "Gone Person", 0)], 1):
        db.execute("INSERT INTO ZWAGROUPMEMBER VALUES (?,?,?,?,?,?)", (i, 3, nm, None, jid, act))
    db.execute("INSERT INTO ZWAPROFILEPUSHNAME VALUES ('b@s.whatsapp.net','Priya')")
    add_wa_msg(db, 10, 1, "I signed the lease on Friday", me=True, days_ago=3)
    add_wa_msg(db, 11, 1, "Great, I will visit in June", days_ago=3)
    add_wa_msg(db, 12, 2, "Anyone up for Saturday?", days_ago=2, push="Jo Park", member=None)
    add_wa_msg(db, 13, 2, "I am in", me=True, days_ago=2)
    add_wa_msg(db, 14, 2, "me too", days_ago=2, push="CIW9/tAGIAxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx")   # a LID blob as a push name must never be shown
    add_wa_msg(db, 15, 3, "dinner at 8?", days_ago=1, member=1, push=None)
    add_wa_msg(db, 16, 4, "BROADCAST SECRET", days_ago=1)
    add_wa_msg(db, 17, 5, "STATUS SECRET", days_ago=1)
    add_wa_msg(db, 18, 6, "COMMUNITY HOME SECRET", days_ago=1)
    add_wa_msg(db, 19, 7, "ANNOUNCEMENT SECRET", days_ago=1)
    add_wa_msg(db, 20, 8, "hello from the blob chat", days_ago=1)
    add_wa_msg(db, 21, 1, "ancient message", days_ago=400)                           # outside the lookback
    add_wa_msg(db, 22, 1, "", days_ago=1)                                              # empty text (media)
    db.commit(); db.close()


def wa(tmp, jids, **kw):
    p = tmp / "ChatStorage.sqlite"
    if not p.exists(): wa_scenario(p)
    return W.WhatsAppSource(jids, db_path=p, now=lambda: NOW, limits=ChatLimits(lookback_days=90), **kw)


# ================================================================ Apple Notes: decoding
def test_decode_body_roundtrip_multibyte_and_skips_unrelated_fields():
    assert N.decode_body(note_blob("Buy milk\nCall Dana")) == "Buy milk\nCall Dana"
    assert N.decode_body(note_blob("café 日本語 🙂")) == "café 日本語 🙂"
    unrelated = varint(1 << 3) + varint(7) + varint(5 << 3 | 5) + b"\0\0\0\0" + varint(6 << 3 | 1) + b"\0" * 8
    assert N.decode_body(note_blob("kept", extra_before=unrelated)) == "kept"                 # varint, fixed32 and fixed64 fields are skipped


@pytest.mark.parametrize("blob", [
    None, b"", b"not gzip at all, but long enough to pass the size check",
    gzip.compress(b"\x08\x01")[:-6],                                                          # truncated gzip
    gzip.compress(ld(2, ld(3, b"\x1b"))),                                                     # a group tag (unknown wire type 3) inside
    gzip.compress(ld(2, ld(9, ld(2, b"x")))),                                                 # no field 3 / 2 where expected
    gzip.compress(varint(2 << 3 | 2) + varint(500) + b"short"),                               # a length that runs past the end
    gzip.compress(ld(2, ld(3, ld(2, b"\xff\xfe\xfa")))),                                      # not UTF-8
    gzip.compress(b"\x80" * 12),                                                              # a varint that never ends
])
def test_decode_body_fails_closed_never_returns_garbage(blob):
    assert N.decode_body(blob) is None


def test_decode_body_refuses_a_decompression_bomb():
    bomb = gzip.compress(ld(2, ld(3, ld(2, b"A" * (N.MAX_BLOB_BYTES + 5000)))))
    assert len(bomb) < 100_000 and N.decode_body(bomb) is None


# ================================================================ Apple Notes: the reader
def test_notes_skip_locked_deleted_undownloaded_undecodable_and_blank(tmp_path):
    p = tmp_path / "NoteStore.sqlite"; db = make_notes_db(p); add_folder(db, 1, "Work")
    add_note(db, 1, "ok-1", "Trip plan", "Flights booked for March", days_ago=5, folder=1)
    add_note(db, 2, "ok-2", None, "Untitled thought about the garden", days_ago=2)                # title falls back to the body's start
    add_note(db, 3, "locked", "Bank PINs", "TOP SECRET PIN 1234", locked=1)
    add_note(db, 4, "gone", "Deleted", "DELETED NOTE TEXT", deleted=1)
    add_note(db, 5, "icloud", "Not downloaded", "", blob=None)
    add_note(db, 6, "bad", "Garbled", "", blob=b"\x1f\x8b\x08" + b"\x00" * 40)
    add_note(db, 7, "blank", "Blank", "   \n  ")
    db.commit(); db.close()
    src = N.NotesSource(db_path=p, now=lambda: NOW)
    (b,) = src.buckets()
    assert b.key == "notes" and [c.id for _, c in b.items] == ["notes:ok-2", "notes:ok-1"]               # newest created first
    texts = " ".join(src.load(c).text for _, c in b.items)
    assert "TOP SECRET" not in texts and "DELETED NOTE" not in texts                                     # never selected from the database
    first = {c.id: c for _, c in b.items}["notes:ok-1"]
    assert first.metadata["folder"] == "Work" and first.metadata["name"] == "Trip plan" and "Notes" == {c.id: c for _, c in b.items}["notes:ok-2"].metadata["folder"]
    assert {c.id: c for _, c in b.items}["notes:ok-2"].metadata["name"].startswith("Untitled thought")
    assert src.health["decode_attempts"] == 4 and not src.health["decode_degraded"]                    # locked/deleted rows are never scanned, undownloaded ones are not decode attempts


def test_notes_are_keyed_on_creation_date_so_an_edit_is_never_re_summarised(tmp_path):
    p = tmp_path / "n.sqlite"; db = make_notes_db(p); add_note(db, 1, "a", "T", "version one", days_ago=3); db.commit()
    k1 = N.NotesSource(db_path=p, now=lambda: NOW).buckets()[0].items[0][0]
    db.execute("UPDATE ZICNOTEDATA SET ZDATA=? WHERE Z_PK=1", (note_blob("version two, edited later"),)); db.commit(); db.close()
    k2 = N.NotesSource(db_path=p, now=lambda: NOW).buckets()[0].items[0][0]
    assert k1 == k2


def test_notes_cap_body_length_and_note_count_and_decode_tripwire(tmp_path):
    p = tmp_path / "n.sqlite"; db = make_notes_db(p)
    add_note(db, 1, "long", "Long", "x" * 20_000, days_ago=1)
    for i in range(2, 8): add_note(db, i, f"n{i}", f"N{i}", f"body {i}", days_ago=i)
    db.commit(); db.close()
    (b,) = N.NotesSource(db_path=p, max_notes=4, now=lambda: NOW).buckets()
    assert len(b.items) == 4 and len(N.NotesSource(db_path=p).load(b.items[0][1]).text) == N.MAX_CONTENT_CHARS
    q = tmp_path / "bad.sqlite"; db = make_notes_db(q)
    for i in range(40): add_note(db, i + 1, f"b{i}", "x", "", blob=b"\x1f\x8b\x08" + b"\x01" * 30)
    db.commit(); db.close()
    s = N.NotesSource(db_path=q); assert s.buckets() == []
    assert s.health["decode_degraded"] and "Apple Notes" in s.health["warning"]


def test_notes_work_on_an_older_layout_and_report_a_missing_date_column(tmp_path):
    p = tmp_path / "old.sqlite"; db = make_notes_db(p, date_cols=("ZCREATIONDATE1",)); add_note(db, 1, "o", "Old layout", "still readable", col="ZCREATIONDATE1"); db.commit(); db.close()
    assert N.NotesSource(db_path=p, now=lambda: NOW).buckets()[0].items[0][1].id == "notes:o"
    q = tmp_path / "none.sqlite"; db = make_notes_db(q, date_cols=()); db.commit(); db.close()
    with pytest.raises(SourceError) as e: N.NotesSource(db_path=q).buckets()
    assert e.value.code == "schema"


def test_notes_check_and_missing_database(tmp_path):
    p = tmp_path / "n.sqlite"; db = make_notes_db(p); add_note(db, 1, "a", "T", "x"); db.commit(); db.close()
    ok, msg = N.NotesSource(db_path=p).check(); assert ok and "1 notes" in msg
    ok, msg = N.NotesSource(db_path=tmp_path / "nope.sqlite").check(); assert not ok and "not found" in msg


# ================================================================ WhatsApp
def test_whatsapp_session_whitelist_and_null_guards(tmp_path):
    buckets = wa(tmp_path, {"*"}).buckets()
    keys = {b.key for b in buckets}
    assert keys == {"whatsapp:14155550101@s.whatsapp.net", "whatsapp:120363001@g.us", "whatsapp:120363002@g.us", "whatsapp:99887766@lid"}
    text = " ".join(c.metadata["windowText"] for b in buckets for _, c in b.items)
    for secret in ("BROADCAST SECRET", "STATUS SECRET", "COMMUNITY HOME SECRET", "ANNOUNCEMENT SECRET", "ancient message"):
        assert secret not in text
    assert "dinner at 8?" in text                                                                   # the unnamed group survived the NOT IN subquery


def test_whatsapp_names_senders_and_never_leaks_an_opaque_blob(tmp_path):
    buckets = {b.key: b for b in wa(tmp_path, {"*"}).buckets()}
    dm = buckets["whatsapp:14155550101@s.whatsapp.net"].items[0][1]
    assert dm.metadata["name"] == "Maya Patel" and dm.metadata["isGroup"] == "0" and "Me: I signed the lease" in dm.metadata["windowText"]
    assert "you (\"Me\") sent 1 of 2 messages" in dm.metadata["windowText"]
    grp = buckets["whatsapp:120363001@g.us"].items[0][1].metadata["windowText"]
    assert "Jo Park: Anyone up for Saturday?" in grp and "a group member: me too" in grp and "CIW9" not in grp
    unnamed = buckets["whatsapp:120363002@g.us"].items[0][1]
    assert unnamed.metadata["name"] == "Sam Lee & Priya" and unnamed.metadata["isGroup"] == "1"       # active members only ("Gone Person" left), push-name fallback
    blob_dm = buckets["whatsapp:99887766@lid"].items[0][1]
    assert blob_dm.metadata["name"] == "Unknown chat" and "CIW9" not in blob_dm.metadata["windowText"]


def test_whatsapp_selection_is_opt_in_per_chat(tmp_path):
    assert wa(tmp_path, None).buckets() == [] and wa(tmp_path, set()).buckets() == []                # nothing chosen: nothing read
    only = wa(tmp_path, {"120363001@g.us"}).buckets()
    assert [b.key for b in only] == ["whatsapp:120363001@g.us"]
    assert "Maya" not in only[0].items[0][1].metadata["windowText"]
    with pytest.raises(SourceError) as e: wa(tmp_path, {"gone@g.us"}).buckets()                      # a chat that no longer exists is an error, not "empty"
    assert e.value.code == "selection"
    with pytest.raises(SourceError): wa(tmp_path, {"status@broadcast"}).buckets()                    # an excluded session can never be selected


def test_whatsapp_windows_are_keyed_by_last_row_newest_first_and_split_by_budget(tmp_path):
    p = tmp_path / "ChatStorage.sqlite"; db = make_wa_db(p); add_session(db, 1, 0, "Big Chat", "1@s.whatsapp.net")
    for i in range(1, 101): add_wa_msg(db, i, 1, f"message number {i} " + "word " * 30, me=i % 3 == 0, days_ago=1)
    db.commit(); db.close()
    (b,) = wa(tmp_path, {"*"}).buckets()
    keys = [k for k, _ in b.items]
    assert len(keys) > 3 and keys == sorted(keys, reverse=True) and keys[0] == (100.0, "")
    ids = [c.id for _, c in b.items]; assert re.fullmatch(r"whatsapp:c1:\d+-\d+", ids[0]) and len(set(ids)) == len(ids)
    assert all(len(c.metadata["windowText"].encode()) < 6_500 for _, c in b.items)


def test_whatsapp_picker_check_and_errors(tmp_path):
    chats = wa(tmp_path, {"*"}).list_chats()
    by = {c.id: c for c in chats}
    assert set(by) == {"14155550101@s.whatsapp.net", "120363001@g.us", "120363002@g.us", "99887766@lid"}
    assert by["120363001@g.us"].is_group and by["120363001@g.us"].message_count == 3 and by["14155550101@s.whatsapp.net"].message_count == 2
    assert [c.last_active for c in chats] == sorted([c.last_active for c in chats], reverse=True)
    ok, msg = wa(tmp_path, set()).check(); assert ok and "messages in WhatsApp" in msg
    ok, msg = W.WhatsAppSource(set(), db_path=tmp_path / "nope.sqlite").check(); assert not ok
    with pytest.raises(SourceError) as e: W.WhatsAppSource({"*"}, db_path=tmp_path / "nope.sqlite").buckets()
    assert e.value.code == "missing"


def test_whatsapp_name_helpers():
    assert W.clean_name("Amrit Sanju Uncle T34/1803") == "Amrit Sanju Uncle T34/1803"               # multi-word is a real name even with a slash
    assert W.clean_name("CIW9/tAGIA") is None and W.clean_name("x" * 25) is None and W.clean_name("  ") is None and W.clean_name(None) is None
    assert W.display_name(None, "14155551234@s.whatsapp.net", None) == "14155551234"
    assert W.display_name("", "55@g.us", ["A", "B", "C", "D"]) == "A, B & 2 others" and W.display_name(None, "x@lid", None) == "Unknown chat"


def test_no_plaintext_copy_of_either_database_is_left_behind(tmp_path):
    before = set(glob.glob(tempfile.gettempdir() + "/arjunos-db-*"))
    p = tmp_path / "n.sqlite"; db = make_notes_db(p); add_note(db, 1, "a", "T", "x"); db.commit(); db.close()
    N.NotesSource(db_path=p).buckets(); wa(tmp_path, {"*"}).buckets(); wa(tmp_path, {"*"}).list_chats()
    with pytest.raises(SourceError): wa(tmp_path, {"zzz@g.us"}).buckets()                                # even on an error path
    assert set(glob.glob(tempfile.gettempdir() + "/arjunos-db-*")) == before


# ================================================================ kbvault + service, end to end
def rules(prompt, n):
    if 'Chat: "' in prompt:
        who = re.search(r'Chat: "([^"]+)"', prompt)[1]
        return json.dumps({"summary": f"The user chatted with {who} about plans.", "title": f"Chat with {who}", "junk": "Climbing" in who})
    if "File path:" in prompt:
        t = re.search(r"File path: (.*)\n", prompt)[1]
        return json.dumps({"summary": f"The user wrote a note: {t}.", "title": "Note", "junk": "garden" in t.lower()})
    return None


class Gen:
    def __init__(self): self.calls = []
    async def __call__(self, prompt, json=True):
        self.calls.append(prompt)
        r = rules(prompt, len(self.calls))
        return r if r is not None else "The user is organising a move and trips."


@pytest.fixture
def world(tmp_path):
    notes_db = tmp_path / "NoteStore.sqlite"; db = make_notes_db(notes_db); add_folder(db, 1, "Home")
    add_note(db, 1, "n1", "Lease checklist", "Sign lease, book movers", days_ago=4, folder=1)
    add_note(db, 2, "n2", "Garden ideas", "tomatoes and basil", days_ago=2, folder=1)
    db.commit(); db.close()
    wa_db = tmp_path / "ChatStorage.sqlite"; wa_scenario(wa_db)
    st = SettingsStore(tmp_path / "s.json")
    st.update(knowledge_enabled=True, knowledge_consented=True, knowledge_whatsapp=True, knowledge_whatsapp_chats=["14155550101@s.whatsapp.net", "120363001@g.us"],
              knowledge_notes=True, knowledge_path=str(tmp_path / "kb"), knowledge_imessage_days=90)
    audit = []
    svc = KnowledgeService(st, tmp_path / "state", audit=lambda **kw: audit.append(kw), clock=lambda: NOW, whatsapp_db=wa_db, notes_db=notes_db, home=tmp_path)
    return SimpleNamespace(svc=svc, st=st, kb=tmp_path / "kb", audit=audit, gen=Gen(), wa=wa_db, notes=notes_db, tmp=tmp_path)


async def test_both_sources_flow_into_the_knowledge_base(world):
    r = await world.svc.run(world.gen)
    assert not r["issues"] and r["kept"] == 2 and r["junk"] == 2           # Lease note + Maya DM kept; garden note + Climbing group judged junk
    tree = {p.relative_to(world.kb).as_posix() for p in world.kb.rglob("*.md")}
    assert {"README.md", "People/Maya Patel.md", "Notes/Home.md"} <= tree and not any(t.startswith("Groups/") for t in tree)
    maya = (world.kb / "People" / "Maya Patel.md").read_text(); assert "(WhatsApp)" in maya and "iMessage" not in maya and "Me:" not in maya
    home = (world.kb / "Notes" / "Home.md").read_text(); assert "Lease checklist" in home and "Garden" not in home and "user's own writing" in home
    readme = (world.kb / "README.md").read_text(); assert "WhatsApp 1" in readme and "Apple Notes 1" in readme and "- Notes:" in readme
    timeline = "".join(p.read_text() for p in (world.kb / "Timeline").glob("*.md")); assert "[[Notes]]" not in timeline and "[[Home]]" in timeline and "[[Maya Patel]]" in timeline
    assert any("File path: Apple Notes" in c for c in world.gen.calls)         # a note is judged by the document prompt
    for secret in ("BROADCAST", "STATUS SECRET", "TOP SECRET", "COMMUNITY HOME", "ANNOUNCEMENT"): assert not any(secret in c for c in world.gen.calls)
    assert world.svc.status()["selected"] == {"imessage_chats": 0, "folders": [], "whatsapp_chats": 2, "notes": True}


async def test_second_run_reads_nothing_then_only_what_is_new(world):
    await world.svc.run(world.gen); n = len(world.gen.calls)
    r2 = await world.svc.run(world.gen); assert r2["done"] == 0 and len(world.gen.calls) == n
    db = sqlite3.connect(world.wa); add_wa_msg(db, 30, 1, "Landed safely, see you at the new place", days_ago=0.5); db.commit(); db.close()
    db = sqlite3.connect(world.notes); db.execute("UPDATE ZICNOTEDATA SET ZDATA=? WHERE Z_PK=1", (note_blob("Lease checklist, edited"),))
    add_note(db, 3, "n3", "Moving day", "boxes labelled by room", days_ago=0.2); db.commit(); db.close()
    r3 = await world.svc.run(world.gen)
    assert r3["done"] == 2                                                      # the new message window and the new note; the EDITED note is not redone
    assert any("Landed safely" in c for c in world.gen.calls[n:]) and any("Moving day" in c for c in world.gen.calls[n:])
    assert not any("edited" in c for c in world.gen.calls[n:])


async def test_nothing_is_read_for_an_unselected_source(world):
    world.st.update(knowledge_whatsapp_chats=[], knowledge_notes=False)
    with pytest.raises(Exception) as e: await world.svc.run(world.gen)
    assert "at least one source" in str(e.value) and not world.gen.calls
    world.st.update(knowledge_whatsapp_chats=["*"])
    r = await world.svc.run(world.gen); assert r["done"] > 0
    assert not any("Lease checklist" in c for c in world.gen.calls)             # notes stayed off


async def test_a_missing_source_is_an_issue_and_the_others_still_run(world):
    world.notes.unlink()
    r = await world.svc.run(world.gen)
    assert [i["source"] for i in r["issues"]] == ["note"] and r["issues"][0]["code"] == "missing" and r["kept"] >= 1
    checks = {c["source"]: c for c in world.svc.check_sources()}
    assert checks["whatsapp"]["ready"] and checks["whatsapp"]["selected"] and not checks["notes"]["ready"]


async def test_notes_decode_collapse_surfaces_a_warning_in_the_run(world):
    db = sqlite3.connect(world.notes)
    for i in range(10, 50): add_note(db, i, f"bad{i}", "x", "", blob=b"\x1f\x8b\x08" + b"\x01" * 30)
    db.commit(); db.close()
    r = await world.svc.run(world.gen)
    assert any("Apple Notes" in w for w in r["warnings"])


async def test_audit_trail_has_counts_never_content(world):
    await world.svc.run(world.gen)
    blob = json.dumps(world.audit)
    for leak in ("Maya", "14155550101", "120363001", "lease", "Lease", "Home", "tomatoes", "@s.whatsapp.net", "@g.us"): assert leak not in blob


def test_chat_pickers_and_the_whatsapp_route_errors_are_typed(world, tmp_path):
    rows = world.svc.list_whatsapp_chats()
    assert {r["id"] for r in rows} >= {"14155550101@s.whatsapp.net", "120363001@g.us"} and all(set(r) == {"id", "name", "is_group", "messages", "last_active"} for r in rows)
    bad = KnowledgeService(world.st, tmp_path / "state2", whatsapp_db=tmp_path / "missing.sqlite")
    from jarvis_bridge.knowledge.service import KnowledgeError
    with pytest.raises(KnowledgeError) as e: bad.list_whatsapp_chats()
    assert e.value.status == 409


def test_settings_validate_the_new_keys(tmp_path):
    st = SettingsStore(tmp_path / "s.json")
    v = st.update(knowledge_whatsapp=1, knowledge_notes="yes", knowledge_whatsapp_chats=[" a@g.us ", "b@s.whatsapp.net"])
    assert v.knowledge_whatsapp is True and v.knowledge_notes is True and v.knowledge_whatsapp_chats == ["a@g.us", "b@s.whatsapp.net"]
    for bad in ([""], ["x" * 1001], ["a\x00b"], "not a list", ["x"] * 2001):
        with pytest.raises(ValueError): st.update(knowledge_whatsapp_chats=bad)
    d = st.value.__class__(); assert d.knowledge_whatsapp is False and d.knowledge_notes is False and d.knowledge_whatsapp_chats == []     # off by default


def test_existing_kinds_render_exactly_as_before():
    from jarvis_bridge.knowledge.cyclestore import NoteDraft
    im = NoteDraft("i1", "imessage:g1", "imessage", "Dana", "g1", "Lease", "The user signed a lease.", NOW, False, {})
    fl = NoteDraft("f1", "file:r", "file", "Documents", "/h/Documents/Taxes/a.pdf", "Taxes", "The user filed taxes.", NOW, False, {})
    out = KB.plan([im, fl], portrait="p", now=NOW)
    assert set(out) >= {"People/Dana.md", "Documents/Taxes.md", "README.md"} and not any(k.startswith("Notes/") for k in out)
    assert "(iMessage 1, files 1). " in out["README.md"] and "WhatsApp" not in out["README.md"] and "Direct messages with Dana (iMessage)." in out["People/Dana.md"]
    assert KB.source_tag(im) == "iMessage · Dana" and "saved file" in KB.source_tag(fl)
