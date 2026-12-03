"""Activity log: one described entry per item a run saved; sensitive items never show a file or note name, and no entry carries content."""
from test_knowledge_pipeline import FakeConn, Gen, opts
from jarvis_bridge.knowledge.activity import ActivityLog, describe
from jarvis_bridge.knowledge.cyclestore import CycleStore
from jarvis_bridge.knowledge.models import Candidate
from jarvis_bridge.knowledge.runner import run


async def test_every_saved_item_is_logged(tmp_path):
    log = ActivityLog(tmp_path / "a.jsonl")
    o = opts(max_items=7); o.on_item = lambda c, v, r, t, **kw: log.add(describe(c, v, r, t, **kw))
    res = await run([FakeConn(10)], CycleStore(), Gen(), o)
    es = log.entries()
    assert len(es) == res.progress.done == 7
    assert sum(log.counts().values()) == 7 and all(e["why"] for e in es)


def test_sensitive_file_hides_its_name_and_title():
    c = Candidate("file:/Users/me/Documents/passport scan.pdf", "file", 1.0, {"path": "/Users/me/Documents/passport scan.pdf", "displayPath": "~/Documents/passport scan.pdf", "name": "passport scan.pdf", "folder": "Documents"})
    e = describe(c, "sensitive", "sensitive", "Passport number 123")
    assert e["status"] == "sensitive" and "passport" not in str(e).lower() and e["label"] == "An item in Documents"
    k = describe(c, "survivor", "survivor", "Trip plans")
    assert k["status"] == "kept" and k["note"] == "Trip plans" and "passport scan.pdf" in k["label"]


def test_chat_shows_sender_date_count_and_reason_only():
    c = Candidate("imessage:c1:1-9", "imessage", 1700000000.0, {"name": "Mum", "msgCount": "9", "isGroup": "0", "displayPath": "iMessage · Mum"})
    e = describe(c, "junk", "model_junk", "Bank code 4411")
    assert e["label"] == "Mum" and e["messages"] == 9 and e["status"] == "skipped" and "note" not in e and "4411" not in str(e)


def test_understood_is_logged_redacted_when_sensitive_and_keep_anyway_overrides(tmp_path):
    c = Candidate("imessage:c1:1-9", "imessage", 1700000000.0, {"name": "Mum", "msgCount": "9", "isGroup": "0"})
    log = ActivityLog(tmp_path / "a.jsonl")
    e = describe(c, "sensitive", "sensitive", "", understood="Mum sent the card 4111 1111 1111 1111 for the trip", bucket="imessage:c1")
    assert "4111 1111" not in e["understood"] and "trip" in e["understood"] and e["keep"]["bucket"] == "imessage:c1"
    log.add(e)
    assert log.find(e["id"])["understood"] == e["understood"]
    log.mark_kept(e["id"])
    got = log.entries()[0]
    assert got["status"] == "kept" and got["overridden"] and "keep" not in got and log.find(e["id"]) is None


async def test_service_keep_anyway_adds_the_note(tmp_path):
    from types import SimpleNamespace
    from jarvis_bridge.knowledge.service import KnowledgeService
    svc = KnowledgeService(SimpleNamespace(value=SimpleNamespace(knowledge_portrait=False, knowledge_path=str(tmp_path / "kb"))), tmp_path / "st")
    c = Candidate("imessage:c1:1-9", "imessage", 1700000000.0, {"name": "Mum", "msgCount": "9", "isGroup": "0"})
    e = describe(c, "junk", "model_junk", "Dinner plans", understood="Mum asked about dinner on Sunday.", bucket="imessage:c1")
    svc.activity.add(e)
    assert (await svc.keep_anyway(e["id"]))["kept"]
    assert [n.summary for n in svc.store.notes()] == ["Mum asked about dinner on Sunday."]


def test_newest_first_filter_and_trim(tmp_path):
    log = ActivityLog(tmp_path / "a.jsonl", max_entries=3)
    for i in range(5): log.add({"status": "kept" if i % 2 else "skipped", "i": i})
    log._trim()
    assert [e["i"] for e in log.entries()] == [4, 3, 2] and [e["i"] for e in log.entries(status="kept")] == [3]
    log.clear(); assert log.entries() == []
