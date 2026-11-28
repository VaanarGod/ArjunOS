# SPDX-License-Identifier: AGPL-3.0-only
"""Self-test for the knowledge system: `python -m jarvis_bridge.knowledge.selftest`, or the app's "Run self-test" button (POST /v1/knowledge/selftest).

It builds SYNTHETIC Apple Notes and WhatsApp databases in a private temporary folder, then drives the real readers, the real runner, the real knowledge-base
builder and the real scheduler rules with a scripted stand-in for the model. It never touches your real messages, notes or files, never calls a model and
never opens the network, and it deletes its temporary folder when it finishes. Each check says what it proved and, when it fails, what to do about it.
"""
from __future__ import annotations
import asyncio, glob, gzip, json, json as _json, shutil, sqlite3, sys, tempfile, time
from pathlib import Path

DAY = 86_400
NOW = 1_790_000_000.0
EPOCH = 978_307_200


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F; n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n: return bytes(out)


def _ld(field: int, payload: bytes) -> bytes:
    return _varint(field << 3 | 2) + _varint(len(payload)) + payload


def _note_blob(text: str) -> bytes: return gzip.compress(_ld(2, _ld(3, _ld(2, text.encode()))))
def _cd(unix: float) -> float: return unix - EPOCH


def _make_notes(path: Path) -> None:
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE ZICCLOUDSYNCINGOBJECT (Z_PK INTEGER PRIMARY KEY, ZIDENTIFIER TEXT, ZTITLE1 TEXT, ZTITLE2 TEXT, ZFOLDER INTEGER, ZNOTEDATA INTEGER, "
               "ZISPASSWORDPROTECTED INTEGER, ZMARKEDFORDELETION INTEGER, ZCREATIONDATE3 REAL)")
    db.execute("CREATE TABLE ZICNOTEDATA (Z_PK INTEGER PRIMARY KEY, ZDATA BLOB)")
    db.execute("INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZTITLE2) VALUES (1, 'Home')")
    for pk, ident, title, body, locked, deleted in ((1, "a", "Lease checklist", "Sign the lease and book movers", 0, 0), (2, "b", "PIN codes", "SELFTEST-LOCKED-SECRET", 1, 0),
                                                    (3, "c", "Old", "SELFTEST-DELETED-SECRET", 0, 1)):
        db.execute("INSERT INTO ZICNOTEDATA VALUES (?,?)", (pk, _note_blob(body)))
        db.execute("INSERT INTO ZICCLOUDSYNCINGOBJECT (Z_PK, ZIDENTIFIER, ZTITLE1, ZFOLDER, ZNOTEDATA, ZISPASSWORDPROTECTED, ZMARKEDFORDELETION, ZCREATIONDATE3) VALUES (?,?,?,?,?,?,?,?)",
                   (100 + pk, ident, title, 1, pk, locked, deleted, _cd(NOW - 3 * DAY)))
    db.commit(); db.close()


def _make_whatsapp(path: Path) -> None:
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE ZWACHATSESSION (Z_PK INTEGER PRIMARY KEY, ZSESSIONTYPE INTEGER, ZPARTNERNAME TEXT, ZCONTACTJID TEXT)")
    db.execute("CREATE TABLE ZWAMESSAGE (Z_PK INTEGER PRIMARY KEY, ZMESSAGEDATE REAL, ZISFROMME INTEGER, ZTEXT TEXT, ZPUSHNAME TEXT, ZCHATSESSION INTEGER, ZGROUPMEMBER INTEGER)")
    db.execute("CREATE TABLE ZWAGROUPMEMBER (Z_PK INTEGER PRIMARY KEY, ZCHATSESSION INTEGER, ZCONTACTNAME TEXT, ZFIRSTNAME TEXT, ZMEMBERJID TEXT, ZISACTIVE INTEGER)")
    db.execute("CREATE TABLE ZWAPROFILEPUSHNAME (ZJID TEXT, ZPUSHNAME TEXT)")
    for row in ((1, 0, "Maya Patel", "14155550101@s.whatsapp.net"), (2, 1, None, "120363002@g.us"), (3, 2, "Broadcast", "status@broadcast"), (4, 4, None, "120363003@g.us")):
        db.execute("INSERT INTO ZWACHATSESSION VALUES (?,?,?,?)", row)
    for pk, chat, text, me in ((10, 1, "I signed the lease on Friday", 1), (11, 1, "Great, I will visit in June", 0), (12, 2, "dinner at 8?", 0), (13, 3, "SELFTEST-BROADCAST-SECRET", 0)):
        db.execute("INSERT INTO ZWAMESSAGE VALUES (?,?,?,?,?,?,?)", (pk, _cd(NOW - 2 * DAY + pk), me, text, None, chat, None))
    db.commit(); db.close()


class _Gen:
    """A scripted stand-in for the model: keeps every note and chat it is shown."""
    def __init__(self): self.calls: list = []

    async def __call__(self, prompt, json=True):
        self.calls.append(prompt)
        if "File path:" in prompt or 'Chat: "' in prompt:
            return _json.dumps({"summary": "The user is arranging a move and keeps a lease checklist.", "title": "Moving", "junk": False})
        return "The user is organising a move."


def _check(cid: str, title: str, fn, fix: str) -> dict:
    t0 = time.monotonic()
    try:
        detail = fn() or "ok"
        return {"id": cid, "title": title, "status": "ok", "message": detail, "fix": "", "ms": int((time.monotonic() - t0) * 1000)}
    except AssertionError as e:
        return {"id": cid, "title": title, "status": "fail", "message": f"Wrong result: {e}", "fix": fix, "ms": int((time.monotonic() - t0) * 1000)}
    except Exception as e:                                                   # a crash is a failure with its name, never a silent skip
        return {"id": cid, "title": title, "status": "fail", "message": f"{type(e).__name__}: {str(e)[:300]}", "fix": fix, "ms": int((time.monotonic() - t0) * 1000)}


def run_selftest() -> list:
    """Returns a list of {id, title, status ('ok'|'fail'), message, fix, ms}. Never raises."""
    from .notes import NotesSource, decode_body
    from .whatsapp import WhatsAppSource
    from .service import KnowledgeService
    from .schedule import KnowledgeScheduler
    from ..settings import SettingsStore
    tmp = Path(tempfile.mkdtemp(prefix="arjunos-selftest-"))
    temp_before = set(glob.glob(tempfile.gettempdir() + "/arjunos-db-*"))
    out: list = []
    try:
        notes_db, wa_db = tmp / "NoteStore.sqlite", tmp / "ChatStorage.sqlite"
        _make_notes(notes_db); _make_whatsapp(wa_db)
        report_fix = "Reinstall the update (python3 install.py) and send me the log file."

        def notes_decode():
            assert decode_body(_note_blob("Buy milk")) == "Buy milk", "a valid note body did not decode"
            assert decode_body(b"x" * 40) is None and decode_body(gzip.compress(b"\x80" * 12)) is None, "garbage was accepted as a note"
            return "gzip + protobuf decoding works; undecodable data is skipped"
        out.append(_check("notes_decode", "Apple Notes bodies decode (and garbage is refused)", notes_decode, report_fix))

        def notes_reader():
            src = NotesSource(db_path=notes_db, now=lambda: NOW)
            (b,) = src.buckets()
            texts = " ".join(src.load(c).text for _, c in b.items)
            assert len(b.items) == 1 and "SELFTEST-LOCKED" not in texts and "SELFTEST-DELETED" not in texts, "locked or deleted notes were read"
            return "reads normal notes; locked and deleted notes are never read"
        out.append(_check("notes_reader", "Apple Notes reader respects locked/deleted notes", notes_reader, report_fix))

        def wa_reader():
            src = WhatsAppSource({"*"}, db_path=wa_db, now=lambda: NOW)
            bs = src.buckets(); keys = {b.key for b in bs}
            text = " ".join(c.metadata["windowText"] for b in bs for _, c in b.items)
            assert keys == {"whatsapp:14155550101@s.whatsapp.net", "whatsapp:120363002@g.us"}, f"unexpected chats {sorted(keys)}"
            assert "SELFTEST-BROADCAST" not in text, "a broadcast list was read"
            assert not WhatsAppSource(set(), db_path=wa_db, now=lambda: NOW).buckets(), "chats were read without being chosen"
            return "reads only real chats; broadcasts are excluded; nothing is read until chats are chosen"
        out.append(_check("whatsapp_reader", "WhatsApp reader respects chat choice and filters", wa_reader, report_fix))

        st = SettingsStore(tmp / "s.json")
        st.update(knowledge_enabled=True, knowledge_consented=True, knowledge_notes=True, knowledge_whatsapp=True, knowledge_whatsapp_chats=["14155550101@s.whatsapp.net"],
                  knowledge_path=str(tmp / "kb"), knowledge_schedule="nightly")
        audit: list = []
        kn = KnowledgeService(st, tmp / "state", audit=lambda **kw: audit.append(kw), clock=lambda: NOW, whatsapp_db=wa_db, notes_db=notes_db, home=tmp)
        gen = _Gen()

        def pipeline():
            r = asyncio.run(kn.run(gen))
            assert not r["issues"], f"source problems: {r['issues']}"
            assert r["kept"] == 2, f"expected 2 kept items, got {r['kept']}"
            tree = {p.relative_to(tmp / "kb").as_posix() for p in (tmp / "kb").rglob("*.md")}
            assert {"README.md", "People/Maya Patel.md", "Notes/Home.md"} <= tree, f"knowledge base files missing: {sorted(tree)}"
            n = len(gen.calls); r2 = asyncio.run(kn.run(gen))
            assert r2["done"] == 0 and len(gen.calls) == n, "a second run re-read items it had already done"
            assert kn.search("lease") != [], "search finds nothing in the new knowledge base"
            return "read, judged, wrote the Markdown knowledge base, and a second run read nothing again"
        out.append(_check("pipeline", "End to end: read -> judge -> knowledge base -> incremental", pipeline,
                          "Check Knowledge → Personal → Setup. If this fails the bridge code itself is wrong: " + report_fix))

        def privacy():
            blob = json.dumps(audit)
            for leak in ("Maya", "14155550101", "lease", "Lease", "@s.whatsapp.net", "SELFTEST"): assert leak not in blob, f"the audit log contains {leak!r}"
            left = set(glob.glob(tempfile.gettempdir() + "/arjunos-db-*")) - temp_before
            assert not left, f"plaintext database copies were left behind: {sorted(left)}"
            return "the audit log holds counts only, and no copy of a database is left on disk"
        out.append(_check("privacy", "Privacy: audit holds counts only, no database copies linger", privacy, report_fix))

        def scheduler():
            async def go():
                clk = [NOW]; gen_fn = lambda: asyncio.sleep(0, result=gen)
                sysm = type("S", (), {"available": 64 * 1024 ** 3, "on_battery": False})()
                sch = KnowledgeScheduler(kn, gen_fn, clock=lambda: clk[0], read_system=lambda: sysm)
                sch.pause(); clk[0] = NOW + DAY; assert await sch.tick() == "paused", "a paused scheduler still ran"
                sch.resume(); sysm.on_battery = True; assert await sch.tick() in ("on_battery", "outside_window"), "ran on battery"
                return "a pause is respected and battery/outside-window runs are skipped"
            return asyncio.run(go())
        out.append(_check("scheduler", "Scheduler honours pause, battery and window", scheduler, report_fix))
    except Exception as e:
        out.append({"id": "setup", "title": "Self-test setup", "status": "fail", "message": f"{type(e).__name__}: {str(e)[:300]}", "fix": "Reinstall the update and send me the log file.", "ms": 0})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def main() -> int:
    results = run_selftest()
    for r in results:
        mark = "PASS" if r["status"] == "ok" else "FAIL"
        print(f"[{mark}] {r['title']}: {r['message']}")
        if r["fix"]: print(f"       what to do: {r['fix']}")
    bad = sum(1 for r in results if r["status"] != "ok")
    print(f"\n{len(results) - bad}/{len(results)} checks passed." + ("" if not bad else " Some checks FAILED: see the lines above."))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
