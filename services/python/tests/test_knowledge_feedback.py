"""The feedback surface: the self-test, the plain-language diagnostics and their HTTP routes. A self-test that cannot fail is worthless, so the
failure paths are tested as hard as the success path."""
import httpx, pytest
from types import SimpleNamespace
from jarvis_bridge.knowledge import diagnostics as D, notes as N, selftest as ST, whatsapp as W
from jarvis_bridge.knowledge.service import KnowledgeService
from jarvis_bridge.settings import SettingsStore
from test_knowledge_schedule import sw            # noqa: F401  (the scheduler fixture: a service with synthetic Notes + WhatsApp)
from test_knowledge_notes_whatsapp import make_notes_db, add_note


# ---------------------------------------------------------------- self-test
def test_selftest_passes_on_healthy_code_and_leaves_nothing_behind():
    import glob, tempfile
    before = set(glob.glob(tempfile.gettempdir() + "/arjunos-selftest-*")) | set(glob.glob(tempfile.gettempdir() + "/arjunos-db-*"))
    rows = ST.run_selftest()
    assert [r["id"] for r in rows] == ["notes_decode", "notes_reader", "whatsapp_reader", "pipeline", "privacy", "scheduler"]
    assert all(r["status"] == "ok" for r in rows), [r for r in rows if r["status"] != "ok"]
    assert set(glob.glob(tempfile.gettempdir() + "/arjunos-selftest-*")) | set(glob.glob(tempfile.gettempdir() + "/arjunos-db-*")) == before


@pytest.mark.parametrize("target,attr,replacement,failing", [
    (N, "decode_body", lambda b: "garbage", {"notes_decode"}),                                       # a decoder that accepts anything
    (W, "SESSION_FILTER", "1=1", {"whatsapp_reader"}),                                                               # a filter that lets broadcasts through
])
def test_selftest_reports_a_broken_reader_with_a_message_and_a_fix(monkeypatch, target, attr, replacement, failing):
    monkeypatch.setattr(target, attr, replacement)
    rows = {r["id"]: r for r in ST.run_selftest()}
    assert failing <= {k for k, r in rows.items() if r["status"] == "fail"}
    for k in failing: assert rows[k]["message"] and rows[k]["fix"]


def test_selftest_never_raises_even_if_everything_is_broken(monkeypatch):
    monkeypatch.setattr(ST, "_make_notes", lambda p: (_ for _ in ()).throw(RuntimeError("disk exploded")))
    rows = ST.run_selftest()
    assert rows and rows[0]["status"] == "fail" and "disk exploded" in rows[0]["message"] and rows[0]["fix"]


def test_selftest_cli_exit_codes(capsys, monkeypatch):
    assert ST.main() == 0 and "6/6 checks passed" in capsys.readouterr().out
    monkeypatch.setattr(N, "decode_body", lambda b: "garbage")
    assert ST.main() == 1 and "FAIL" in capsys.readouterr().out


# ---------------------------------------------------------------- diagnostics (pure)
SYS = SimpleNamespace(available=16 * 1024 * D.MB, on_battery=False)


def rows_for(sw, sources=None, *, model=(True, ""), sysmem=SYS):
    return D.build(sw.kn, sources=sources or [], model_ok=model[0], model_message=model[1], sysmem=sysmem, schedule=sw.sch.describe())


def by(rows, cid): return next(r for r in rows if r["id"] == cid)


def test_classify_maps_source_messages_to_codes():
    from jarvis_bridge.knowledge.sqlite_util import FDA_HINT
    assert D.classify(FDA_HINT) == "fda" and D.classify("Database not found at /x.") == "missing"
    assert D.classify("The database layout is not what ArjunOS expects (x).") == "schema" and D.classify("Some selected conversations are no longer available.") == "selection"
    assert D.classify("???") == "io"


def test_healthy_setup_reads_healthy(sw):
    rows = rows_for(sw, sw.kn.check_sources())
    assert by(rows, "feature")["status"] == "ok" and by(rows, "model")["status"] == "ok" and by(rows, "folder")["status"] == "ok"
    assert by(rows, "source_notes")["status"] == "ok" and by(rows, "source_whatsapp")["status"] == "ok"
    assert by(rows, "schedule")["status"] == "info" and "first analysis" in by(rows, "schedule")["message"]       # nightly, but the user has not started one yet
    assert D.summary(rows)["status"] == "info"


def test_every_problem_comes_with_a_plain_fix(sw):
    sw.st.update(knowledge_consented=False)
    r = by(rows_for(sw), "feature"); assert r["status"] == "warn" and "consent" in r["message"] and r["fix"]
    sw.st.update(knowledge_consented=True)
    fda = [{"source": "notes", "selected": True, "ready": False, "message": "macOS blocked access. Give ArjunOS Full Disk Access in System Settings"}]
    r = by(rows_for(sw, fda), "source_notes"); assert r["status"] == "fail" and "Full Disk Access" in r["fix"] and "restart" not in r["message"].lower() or r["fix"]
    r = by(rows_for(sw, [{"source": "whatsapp", "selected": True, "ready": False, "message": "Database not found at /x."}]), "source_whatsapp")
    assert r["status"] == "fail" and "turn the source off" in r["fix"]
    r = by(rows_for(sw, model=(False, "Choose a local model for the knowledge base first.")), "model"); assert r["status"] == "fail" and "Ollama" in r["fix"]
    assert D.summary(rows_for(sw, model=(False, "x")))["status"] == "fail"
    low = SimpleNamespace(available=500 * D.MB, on_battery=False)
    r = by(rows_for(sw, sysmem=low), "memory"); assert r["status"] == "warn" and "Close other apps" in r["fix"]


def test_whatsapp_with_no_chats_chosen_is_a_warning_not_ok(sw):
    sw.st.update(knowledge_whatsapp_chats=[])
    r = by(rows_for(sw, [{"source": "whatsapp", "selected": False, "ready": True, "message": "5 messages in WhatsApp"}]), "source_whatsapp")
    assert r["status"] == "warn" and "Choose which chats" in r["fix"]


def test_unwritable_knowledge_folder_is_a_failure(sw, monkeypatch):
    import os
    monkeypatch.setattr(os, "access", lambda p, m: False)
    r = by(rows_for(sw), "folder"); assert r["status"] == "fail" and "Choose another folder" in r["fix"]


async def test_last_run_outcomes_are_explained(sw):
    await sw.kn.run(sw.gen)
    r = by(rows_for(sw), "last_run"); assert r["status"] == "ok" and "read" in r["message"]
    sw.kn.last_run = {"issues": [{"source": "note", "code": "fda", "message": "blocked"}], "warnings": ["Many Apple Notes could not be decoded."], "model_unavailable": True, "disk_full": True, "capped": True}
    rows = rows_for(sw)
    assert by(rows, "last_run_issue")["fix"].startswith("Open System Settings") and by(rows, "last_run_warning")["status"] == "warn"
    assert by(rows, "last_run_model")["status"] == "warn" and by(rows, "last_run_disk")["status"] == "fail" and by(rows, "last_run_more")["status"] == "info"
    sw.kn.last_run = {"error": "The analysis stopped (OSError)."}
    assert by(rows_for(sw), "last_run")["status"] == "fail"


async def test_schedule_rows(sw):
    await sw.kn.run(sw.gen)
    assert by(rows_for(sw), "schedule")["status"] == "ok" and "next around" in by(rows_for(sw), "schedule")["message"]
    sw.sch.pause(); r = by(rows_for(sw), "schedule"); assert r["status"] == "warn" and "Resume" in r["fix"]
    sw.sch.resume(); sw.sch._save(last_outcome="no_model")
    r = by(rows_for(sw), "schedule_last"); assert r["status"] == "warn" and "Ollama" in r["fix"]
    sw.st.update(knowledge_schedule="off"); assert by(rows_for(sw), "schedule")["status"] == "info"


def test_diagnostics_contain_no_content(sw):
    import json
    blob = json.dumps(rows_for(sw, sw.kn.check_sources()))
    for leak in ("Maya", "Lease", "lease", "Plan 1", "body of plan", "@s.whatsapp.net", "14155550101"): assert leak not in blob


# ---------------------------------------------------------------- HTTP
async def test_http_diagnostics_and_selftest(tmp_path):
    from jarvis_bridge.api.server import create_app
    app = create_app(tmp_path / "st", "t" * 40, offline=True)
    tr = httpx.ASGITransport(app=app); h = {"Authorization": "Bearer " + "t" * 40}
    async with httpx.AsyncClient(transport=tr, base_url="http://127.0.0.1", headers=h) as c:
        r = await c.get("/v1/knowledge/diagnostics"); j = r.json()
        assert r.status_code == 200 and j["status"] == "info" and j["checks"] and all(set(x) == {"id", "title", "status", "message", "fix"} for x in j["checks"])
        await c.put("/v1/settings", json={"knowledge_enabled": True, "knowledge_consented": True, "knowledge_notes": True})
        j = (await c.get("/v1/knowledge/diagnostics")).json(); ids = {x["id"]: x for x in j["checks"]}
        assert j["status"] == "fail" and ids["model"]["status"] == "fail" and "local model" in ids["model"]["message"].lower() and ids["model"]["fix"]
        assert ids["source_notes"]["status"] == "fail" and ids["source_notes"]["fix"]                                  # no Notes database on this machine: explained, with a fix
        st = await c.post("/v1/knowledge/selftest"); assert st.status_code == 200 and st.json()["status"] == "ok" and len(st.json()["checks"]) == 6
    async with httpx.AsyncClient(transport=tr, base_url="http://127.0.0.1") as anon:
        assert (await anon.get("/v1/knowledge/diagnostics")).status_code == 401 and (await anon.post("/v1/knowledge/selftest")).status_code == 401
