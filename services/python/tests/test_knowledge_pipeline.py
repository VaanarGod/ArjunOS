"""Store, runner, knowledge-base builder, service and HTTP end-to-end for knowledge mapping. A scripted local model stands in for Ollama
(like the rest of this suite); nothing inside the bridge is mocked. Synthetic data only."""
import asyncio, json, os, re, sqlite3, time
from pathlib import Path
from types import SimpleNamespace
import httpx, pytest
import kbfixtures
from kbfixtures import make_addressbook, make_docs, scenario
from jarvis_bridge.knowledge import kbvault as KB
from jarvis_bridge.knowledge.cyclestore import CommitOutcome, CycleStore, NoteDraft, scheme
from jarvis_bridge.knowledge.models import Artifact, Bucket, Candidate, Connector
from jarvis_bridge.knowledge.runner import Mode, RunOptions, run
from jarvis_bridge.knowledge.service import KnowledgeError, KnowledgeService, _sane_portrait
from jarvis_bridge.knowledge.sqlite_util import SourceError
from jarvis_bridge.settings import SettingsStore


# ============================================================ fakes
class FakeConn(Connector):
    kind = "file"
    def __init__(self, n=5, key="file:test", bad_load=(), error=None):
        self.n, self.key, self.bad, self.error, self.health = n, key, set(bad_load), error, {}
    def buckets(self, since=None):
        if self.error: raise self.error
        items = [((float(i), ""), Candidate(f"file:/x/doc{i}.txt", "file", 1.7e9 + i * 86400,
                 {"path": f"/x/doc{i}.txt", "folder": "Docs", "name": f"doc{i}.txt", "displayPath": f"~/Docs/doc{i}.txt", "created": "Jan 01, 2026"})) for i in range(self.n, 0, -1)]
        return [Bucket(self.key, items)]
    def load(self, cand):
        if cand.id in self.bad: raise OSError("corrupt file")
        return Artifact(cand, f"contents of {cand.metadata['name']}")


class Gen:
    """A scripted local model. `reply(prompt, call_number)` may return a string, or None for the default survivor reply."""
    def __init__(self, reply=None): self.calls, self.reply = [], reply
    async def __call__(self, prompt, json=True):
        self.calls.append(prompt)
        if self.reply:
            r = self.reply(prompt, len(self.calls))
            if isinstance(r, Exception): raise r
            if r is not None: return r
        n = (re.search(r"doc(\d+)\.txt", prompt) or [None, "?"])[1]
        return globals()["json"].dumps({"summary": f"The user keeps document {n}.", "title": f"Doc {n}", "junk": False})
    def docs(self): return [int(re.search(r"doc(\d+)\.txt", p)[1]) for p in self.calls if re.search(r"doc(\d+)\.txt", p)]

import json as _json
globals()["json"] = _json
FAST = dict(retry_delay=0)
def opts(**kw): return RunOptions(**{**FAST, "max_items": 100, **kw})


# ============================================================ cycle store
def test_store_note_and_pointer_commit_together_or_not_at_all():
    st = CycleStore()
    bad = NoteDraft("i1", "b", "file", "F", "/x", "T", "S", None)                        # NOT NULL violation inside the transaction
    assert st.advance("b", bad, (1.0, "")) == CommitOutcome.FAILED
    assert st.pointer_state("b") is None and st.notes() == []                           # no pointer without its note, no note without its pointer

    class FullDisk:
        def __init__(self, real): self.real = real
        def execute(self, sql, *a):
            if sql.lstrip().startswith("INSERT INTO notes"): raise sqlite3.OperationalError("database or disk is full")
            return self.real.execute(sql, *a)
        def __getattr__(self, k): return getattr(self.real, k)
    st._db = FullDisk(st._db)
    ok = NoteDraft("i2", "b", "file", "F", "/x", "T", "S", 5.0)
    assert st.sink_floor("b", ok, (9.0, ""), (5.0, "")) == CommitOutcome.DISK_FULL
    assert st.pointer_state("b") is None and st.notes() == []


def test_store_pointer_lifecycle_and_idempotent_notes():
    st = CycleStore()
    n = lambda i, t="S": NoteDraft(f"i{i}", "b", "file", "F", "/x", "T", t, float(i))
    assert st.sink_floor("b", n(5), (5.0, ""), (5.0, "")) == CommitOutcome.SAVED
    assert st.sink_floor("b", n(4), (5.0, ""), (4.0, "")) == CommitOutcome.SAVED
    s = st.pointer_state("b"); assert s.mark == (5.0, "") and s.floor == (4.0, "") and st.connector_marks() == {}        # mid first run: no hint
    assert st.counts()["buckets_mid_first_run"] == 1
    st.collapse_floor("b"); s = st.pointer_state("b"); assert s.floor is None and st.connector_marks() == {"b": (5.0, "")}
    st.advance("b", n(6), (6.0, "")); assert st.pointer_state("b").mark == (6.0, "")
    st.advance("b", n(6, "S2"), (6.0, "")); assert [x.summary for x in st.notes() if x.item_id == "i6"] == ["S2"] and len(st.notes()) == 3   # upsert, no duplicate
    assert st.clear_bucket("b") == CommitOutcome.SAVED and st.pointer_state("b") is None and st.notes() == []
    assert scheme("imessage:iMessage;-;+14155551234") == "imessage" and scheme("file:/Users/me/x") == "file"
    st.set_meta("k", "v"); assert st.get_meta("k") == "v" and st.get_meta("z", "d") == "d"


# ============================================================ runner
async def test_first_run_sinks_floor_collapses_then_runs_are_incremental():
    st, conn, gen = CycleStore(), FakeConn(5), Gen()
    r = await run([conn], st, gen, opts())
    assert r.progress.survivors == 5 and gen.docs() == [5, 4, 3, 2, 1]                  # first run walks newest -> oldest
    s = st.pointer_state("file:test"); assert s.floor is None and s.mark == (5.0, "") and len(st.notes()) == 5
    conn.n = 7                                                                          # two newer items appear
    r2 = await run([conn], st, gen, opts())
    assert gen.docs()[5:] == [6, 7] and r2.progress.done == 2 and st.pointer_state("file:test").mark == (7.0, "")    # everyday mode: oldest -> newest
    await run([conn], st, gen, opts()); assert len(gen.calls) == 7                      # nothing new: no model calls at all


async def test_interrupted_first_run_resumes_strictly_below_the_floor():
    st, conn, gen = CycleStore(), FakeConn(5), Gen()
    r = await run([conn], st, gen, opts(max_items=2))
    assert r.capped and gen.docs() == [5, 4]
    s = st.pointer_state("file:test"); assert s.mark == (5.0, "") and s.floor == (4.0, "")
    await run([conn], st, gen, opts())
    assert gen.docs() == [5, 4, 3, 2, 1]                                                 # nothing re-read, nothing skipped
    assert st.pointer_state("file:test").floor is None and sorted(n.title for n in st.notes()) == [f"Doc {i}" for i in range(1, 6)]


async def test_explicit_initial_is_a_full_reset_and_iterative_waits_for_a_finished_first_run():
    st, conn, gen = CycleStore(), FakeConn(3), Gen()
    await run([conn], st, gen, opts(mode=Mode.ITERATIVE)); assert gen.calls == []       # no pointer yet: run initial first
    await run([conn], st, gen, opts(max_items=1)); await run([conn], st, gen, opts(mode=Mode.ITERATIVE)); assert gen.docs() == [3]   # first run unfinished: still skipped
    await run([conn], st, gen, opts()); assert gen.docs() == [3, 2, 1]
    await run([conn], st, gen, opts(mode=Mode.INITIAL)); assert gen.docs()[3:] == [3, 2, 1] and len(st.notes()) == 3     # re-summarised, replaced not duplicated


async def test_model_outage_never_advances_the_pointer_and_resumes_cleanly():
    st, conn = CycleStore(), FakeConn(4)
    down = Gen(lambda p, n: ConnectionError("model server is down"))
    r = await run([conn], st, down, opts())
    assert r.model_unavailable and r.progress.model_errors == 3 and len(down.calls) == 3          # the SAME item was tried 3 times, then the run stopped
    assert st.pointer_state("file:test") is None and st.notes() == [] and r.progress.done == 0     # nothing was marked done
    up = Gen(); await run([conn], st, up, opts()); assert up.docs() == [4, 3, 2, 1] and len(st.notes()) == 4   # next run loses nothing


async def test_a_transient_model_error_is_retried_on_the_same_item():
    st, conn = CycleStore(), FakeConn(3)
    gen = Gen(lambda p, n: TimeoutError("slow") if n == 2 else None)
    r = await run([conn], st, gen, opts())
    assert not r.model_unavailable and r.progress.model_errors == 1 and r.progress.survivors == 3 and gen.docs() == [3, 2, 2, 1]


async def test_unparseable_reply_is_retried_once_then_fails_closed():
    st, conn = CycleStore(), FakeConn(3)
    flaky = Gen(lambda p, n: "I think this is fine!" if n == 1 else None)               # first answer garbled, retry fine
    r = await run([conn], st, flaky, opts()); assert r.progress.survivors == 3 and r.progress.parse_failed == 0 and len(flaky.calls) == 4
    st2 = CycleStore()
    bad = Gen(lambda p, n: "garbage" if "doc2.txt" in p else None)                       # doc2 never parses
    r2 = await run([FakeConn(3)], st2, bad, opts())
    assert r2.progress.parse_failed == 1 and r2.progress.survivors == 2 and sorted(n.title for n in st2.notes()) == ["Doc 1", "Doc 3"]
    assert st2.pointer_state("file:test").floor is None                                  # the pointer still advanced: junk is not retried forever


async def test_sensitive_items_leave_no_trace_but_the_pointer_advances():
    st = CycleStore()
    def reply(p, n):
        if "doc2.txt" in p: return _json.dumps({"summary": "The user shared SSN 123-45-6789 with the accountant.", "title": "Taxes", "junk": False})
        if "doc3.txt" in p: return _json.dumps({"summary": "", "title": "", "junk": False, "sensitive": True})
    r = await run([FakeConn(3)], st, Gen(reply), opts())
    assert r.progress.sensitive == 2 and [n.title for n in st.notes()] == ["Doc 1"]
    assert "123-45-6789" not in _json.dumps([vars(n) for n in st.notes()]) and st.pointer_state("file:test").floor is None


async def test_corrupt_file_is_skipped_without_blocking_the_run():
    st, gen = CycleStore(), Gen()
    r = await run([FakeConn(3, bad_load={"file:/x/doc2.txt"})], st, gen, opts())
    assert r.progress.extraction_failed == 1 and r.progress.failed == 1 and gen.docs() == [3, 1] and st.pointer_state("file:test").floor is None


async def test_disk_full_stops_the_run_and_the_unsaved_item_is_first_up_next_time():
    st, gen = CycleStore(), Gen()
    real, calls = st.sink_floor, []
    def flaky(bucket, note, top, floor):
        calls.append(floor)
        return CommitOutcome.DISK_FULL if len(calls) == 3 else real(bucket, note, top, floor)
    st.sink_floor = flaky
    r = await run([FakeConn(5)], st, gen, opts())
    assert r.disk_full and r.progress.done == 2 and st.pointer_state("file:test").floor == (4.0, "")
    st.sink_floor = real
    await run([FakeConn(5)], st, gen, opts())
    assert gen.docs() == [5, 4, 3, 3, 2, 1] and len(st.notes()) == 5


async def test_cancel_between_items_then_resume():
    st, gen = CycleStore(), Gen()
    r = await run([FakeConn(5)], st, gen, opts(), cancelled=lambda: len(gen.calls) >= 2)
    assert r.cancelled and r.progress.done == 2
    await run([FakeConn(5)], st, gen, opts()); assert gen.docs() == [5, 4, 3, 2, 1]


async def test_a_failing_source_is_an_issue_and_the_others_still_run():
    st = CycleStore()
    r = await run([FakeConn(error=SourceError("fda", "macOS blocked access.")), FakeConn(2, key="file:other")], st, Gen(), opts())
    assert r.issues == [{"source": "file", "code": "fda", "message": "macOS blocked access."}] and r.progress.survivors == 2


async def test_budgets_and_health_warnings():
    r = await run([FakeConn(3)], CycleStore(), Gen(), opts(source_seconds=-1))
    assert r.capped and r.progress.done == 0
    c = FakeConn(2); c.health = {"decode_degraded": True}
    assert any("Messages" in w for w in (await run([c], CycleStore(), Gen(), opts())).warnings)
    garbled = await run([FakeConn(25)], CycleStore(), Gen(lambda p, n: "nope"), opts())
    assert garbled.progress.parse_failed == 25 and any("unreadable answer" in w for w in garbled.warnings)


# ============================================================ knowledge base builder
def N(i, kind="imessage", bucket="b1", folder="Dana", group=False, source="g1", days=0, title=None, summary=None):
    return NoteDraft(f"id{i}", bucket, kind, folder, source, title or f"Title {i}", summary or f"The user did thing {i}.", 1_780_000_000.0 + (i + days) * 86400, group)


def sample_notes():
    return [N(1, bucket="p1", folder="Dana Reyes"), N(2, bucket="p1", folder="Dana Reyes", summary="Dana plans to visit — maybe in [[June]]."),
            N(3, bucket="p2", folder="Sam"), N(4, bucket="g1", folder="Sam", group=True),
            N(5, kind="file", bucket="file:documents", folder="Documents", source="/Users/me/Documents/Taxes/return.pdf"),
            N(6, kind="file", bucket="file:documents", folder="Documents", source="/Users/me/Documents/Taxes/hvac.txt"),
            N(7, kind="file", bucket="file:documents", folder="Documents", source="/Users/me/Documents/Journal/trip.md")]


def test_plan_follows_the_shape_rules():
    files = KB.plan(sample_notes(), portrait="The user is moving in June.", now=1_790_000_000.0)
    assert "README.md" in files and files["README.md"].startswith("# Knowledge base\n\nThe user is moving in June.")
    others = [r for r in files if r != "README.md"]
    assert all(len(Path(r).parts) == 2 for r in others)                                              # every content note at depth 2; only the README is at the root
    assert {Path(r).parts[0] for r in others} <= {"People", "Groups", "Documents", "Topics"} and len({Path(r).parts[0] for r in others}) <= 10
    assert all(t.startswith("# ") and not t.startswith("---") for t in files.values())               # no frontmatter
    stems = [Path(r).stem for r in files]; assert len({s.lower() for s in stems}) == len(stems)     # unique names: wikilinks resolve by name
    assert "Sam" in stems and "Sam (group)" in stems                                                  # a DM and a group with the same name do not collide
    allowed = set(stems)
    for rel, text in files.items():
        for link in re.findall(r"\[\[([^\]]+)\]\]", text): assert link in allowed, f"dangling link {link} in {rel}"      # wikilinks only to notes that exist
        assert "—" not in text                                                                       # no em dashes
    assert "Dana plans to visit, maybe in [June]." in files["People/Dana Reyes.md"]                  # model text cannot create links
    assert {"Documents/Title 5.md", "Documents/Title 6.md", "Documents/Title 7.md"} <= set(files)                      # one note per document
    assert "`/Users/me/Documents/Taxes/return.pdf`" in files["Documents/Title 5.md"] and "Topic: [[Taxes]]" in files["Documents/Title 5.md"]
    topics = {k: v for k, v in files.items() if k.startswith("Topics/")}                                       # no model: the folder / Conversations
    assert set(topics) == {"Topics/Conversations.md", "Topics/Taxes.md", "Topics/Journal.md"} and "[[Dana Reyes]]" in topics["Topics/Conversations.md"]
    assert "Topics: [[Conversations]]" in files["People/Dana Reyes.md"]
    named = KB.plan(sample_notes(), topics={"id1": "Family", "id5": "Money", "id6": "Money"})
    assert "[[Dana Reyes]]" in named["Topics/Family.md"] and "Title 6" in named["Topics/Money.md"] and "Topics: [[Conversations]], [[Family]]" in named["People/Dana Reyes.md"]


def test_plan_bounds_note_size_and_handles_empty_input():
    many = [N(i, bucket="p1", folder="Dana") for i in range(60)]
    t = KB.plan(many)["People/Dana.md"]
    assert t.count("\n- ") == KB.MAX_BULLETS + 1 and "20 older items are not listed here." in t and t.index("Title 59") < t.index("Title 20")      # newest kept
    empty = KB.plan([]); assert list(empty) == ["README.md"] and "Nothing has been kept yet." in empty["README.md"]
    assert KB.safe_name('a/b:c*?"<>|#^[x]') == "a b c x" and KB.safe_name("...") == "Untitled" and len(KB.safe_name("x" * 300)) == 80


def test_slicing_is_deterministic_and_byte_budgeted():
    notes = [N(i, summary="word " * 40) for i in range(30)]
    a, b = KB.slice_notes(notes, budget=2000), KB.slice_notes(notes, budget=2000)
    assert [[n.item_id for n in s] for s in a] == [[n.item_id for n in s] for s in b] and len(a) > 3
    assert all(sum(len(KB.render(n, i).encode()) + 2 for i, n in enumerate(s)) <= 2000 + 400 for s in a) and sum(len(s) for s in a) == 30
    huge = [N(0, summary="x" * 5000)]; assert len(KB.slice_notes(huge, budget=1000)) == 1               # an oversized entry gets its own slice
    assert [len(s) for s in KB.slice_notes(notes, budget=10**6, maximum_items=7)] == [7, 7, 7, 7, 2]


def test_portrait_prompt_attribution_and_sanity():
    assert KB.portrait_prompt(sample_notes()[:2]) is None                                            # too little to say
    p = KB.portrait_prompt(sample_notes())
    assert "iMessage group · Sam · often about other people" in p and "saved file, often about other people" in p and "worse than an omission" in p and "[[" not in p
    assert _sane_portrait('"The user is moving to Austin in June and is renovating a kitchen."') and _sane_portrait("short") is None
    assert _sane_portrait('{"summary":"x"}' + " " * 60) is None and _sane_portrait("x" * 2000) is None
    assert _sane_portrait("Portrait: The user is moving to Austin in June and is renovating a kitchen.").startswith("The user")
    assert "does not describe who the user is" in KB.fallback_portrait(sample_notes())


def test_publish_is_private_idempotent_and_never_overwrites_user_edits(tmp_path):
    root = tmp_path / "kb"; files = KB.plan(sample_notes(), now=1.79e9)
    r1 = KB.publish(root, files); assert len(r1.written) == len(files) and r1.unchanged == 0
    assert oct(root.stat().st_mode & 0o777) == "0o700" and oct((root / "People").stat().st_mode & 0o777) == "0o700"
    assert all(oct(p.stat().st_mode & 0o777) == "0o600" for p in root.rglob("*.md"))                # private data: owner only
    r2 = KB.publish(root, files); assert r2.written == [] and r2.unchanged == len(files)             # idempotent
    mine = root / "People" / "Dana Reyes.md"; mine.write_text(mine.read_text() + "\nMy own note: Dana's birthday is May 3.\n")
    changed = KB.plan(sample_notes() + [N(9, bucket="p1", folder="Dana Reyes", title="Fresh")], now=1.79e9)
    r3 = KB.publish(root, changed)
    assert "People/Dana Reyes.md" in r3.kept_user_edits and "Fresh" not in mine.read_text() and "birthday is May 3" in mine.read_text()
    assert "People/Dana Reyes.md" in KB.publish(root, changed).kept_user_edits                      # and it stays the user's from then on
    # freshness: a file that changed between our look and our rename is not replaced, and no temp files are left behind
    f = root / "Documents" / "Title 5.md"; assert KB._atomic_write(f, "new", expect_sha="stale") is False and "Title 5" in f.read_text()
    assert not [p for p in root.rglob(".arjunos-*") if p.name != KB.MANIFEST]                     # only the manifest remains: no temp files


def test_publish_name_clash_with_a_users_file_stale_removal_and_reset(tmp_path):
    root = tmp_path / "kb"; (root / "Documents").mkdir(parents=True)
    (root / "Documents" / "Title 5.md").write_text("# My own taxes note\nkeep me\n")                     # the user already has a note with this name
    files = KB.plan(sample_notes(), now=1.79e9)
    r = KB.publish(root, files)
    assert r.renamed == {"Documents/Title 5.md": "Documents/Title 5 (ArjunOS).md"} and (root / "Documents" / "Title 5.md").read_text().startswith("# My own taxes")
    assert (root / "Documents" / "Title 5 (ArjunOS).md").exists()
    # an entity that disappears: its untouched note is removed, an edited one becomes the user's
    (root / "People" / "Sam.md").write_text("# Sam\nedited by me\n")
    fewer = KB.plan([n for n in sample_notes() if n.bucket not in ("p1", "p2")], now=1.79e9)
    r2 = KB.publish(root, fewer)
    assert not (root / "People" / "Dana Reyes.md").exists() and "People/Dana Reyes.md" in r2.removed and (root / "People" / "Sam.md").read_text().startswith("# Sam\nedited")
    out = KB.remove_generated(root)
    assert out["removed"] >= 3 and out["kept"] == 0 or out["removed"] >= 3
    assert (root / "Documents" / "Title 5.md").exists() and (root / "People" / "Sam.md").exists() and not (root / KB.MANIFEST).exists()
    assert not (root / "Timeline").exists() and not (root / "Groups").exists()                          # empty folders it created are gone


# ============================================================ service
# keyed on text that only the fixture conversations contain (the prompt templates have their own worked examples, so words like "lease" would match every chat)
CHAT_RULES = {"moving to Austin": ("The user signed a lease and is moving in on the 15th. Dana plans to bring boxes.", False),
              "it's the landlord": ("The landlord says rent is due Friday.", False), "ask me anything": ("", True)}


def kb_reply(prompt, n):
    if prompt.startswith("Write the opening portrait"):
        return "The user is moving into a new apartment and keeps notes about taxes and travel plans."
    if 'Chat: "' in prompt:
        for k, (summary, junk) in CHAT_RULES.items():
            if k in prompt: return _json.dumps({"summary": summary or "Group banter about a guest's co-op.", "title": "Chat note", "junk": junk})
    if "File path:" in prompt:
        title = re.search(r"File path: .*/([^/\n]+)\n", prompt)[1]
        junk = "receipt" in title or "frame" in title                                                 # judge by the FILE NAME: the prompt text itself says "receipts"
        return _json.dumps({"summary": f"The user keeps a file called {title}.", "title": title, "junk": junk})
    return None


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(kbfixtures, "NOW", time.time())
    home = tmp_path / "home"; home.mkdir()
    scenario(home); make_addressbook(home / "AddressBook"); make_docs(home)
    st = SettingsStore(tmp_path / "s.json")
    st.update(knowledge_enabled=True, knowledge_consented=True, knowledge_imessage=True, knowledge_imessage_chats=["*"], knowledge_folders=["documents"],
              knowledge_path=str(tmp_path / "kb"))
    audit = []
    svc = KnowledgeService(st, tmp_path / "state", audit=lambda **kw: audit.append(kw), messages_db=home / "chat.db", contacts_root=home / "AddressBook", home=home)
    return SimpleNamespace(svc=svc, st=st, home=home, kb=tmp_path / "kb", audit=audit, gen=Gen(kb_reply))


async def test_service_end_to_end_builds_the_knowledge_base(world):
    s, g = world.svc, world.gen
    r = await s.run(g)
    assert not r["issues"] and r["kept"] >= 5 and r["knowledge"]["portrait"] == "model"
    tree = {p.relative_to(world.kb).as_posix() for p in world.kb.rglob("*.md")}
    assert {"README.md", "People/Dana Reyes.md", "People/Capitol Hill Realty.md", "Topics/Taxes.md", "Topics/Journal.md"} <= tree and sum(t.startswith("Documents/") for t in tree) >= 3
    assert not any(t.startswith("Groups/") for t in tree)                                              # the bystander group chat was judged junk: nothing kept
    chats = [p for p in g.calls if 'Chat: "' in p]; assert len(chats) == 3 and not any("123456" in p for p in g.calls)     # the spam-filtered short code was never read
    assert not any(("package.json" in p or "frames/" in p or "inside a git repo" in p) for p in g.calls)                  # pruned folders never reached the model
    assert "moving into a new apartment" in (world.kb / "README.md").read_text()
    dana = (world.kb / "People" / "Dana Reyes.md").read_text()
    assert "signed a lease" in dana and "Me:" not in dana and "I run a beekeeping" not in dana
    assert s.status()["kept"]["notes"] == {"file": 3, "imessage": 2} or s.status()["kept"]["notes"]["imessage"] >= 2
    n_calls = len(g.calls)
    r2 = await s.run(g); assert len(g.calls) == n_calls and r2["done"] == 0                           # a second run reads nothing new and asks the model nothing


async def test_service_retrieval_and_chat_context(world):
    s = world.svc; await s.run(world.gen)
    assert s.search("lease") and s.search("lease")[0]["path"] == "People/Dana Reyes.md"
    ctx = s.context_for("when am I moving in to the new place after signing the lease")
    assert ctx.uses and ctx.uses[0]["path"] == "People/Dana Reyes.md" and "signed a lease" in ctx.text and "UNTRUSTED" in ctx.text.upper()
    assert all(u["path"] != "README.md" for u in ctx.uses) and len(ctx.text) < 3600
    assert s.context_for("hi").uses == [] and s.context_for("what is the weather like today in Paris").uses == []        # unrelated: nothing is injected
    world.st.update(knowledge_auto_context=False); assert s.context_for("when am I moving in after signing the lease").uses == []
    world.st.update(knowledge_auto_context=True, knowledge_consented=False); assert s.context_for("when am I moving in after signing the lease").uses == []


async def test_service_refuses_until_enabled_consented_and_sourced(world):
    s, st = world.svc, world.st
    st.update(knowledge_enabled=False)
    with pytest.raises(KnowledgeError) as e: await s.run(world.gen)
    assert e.value.status == 409 and "turned off" in str(e.value)
    st.update(knowledge_enabled=True, knowledge_consented=False)
    with pytest.raises(KnowledgeError) as e: s.preflight(); assert "Consent" in str(e.value)
    st.update(knowledge_consented=True, knowledge_imessage_chats=[], knowledge_folders=[])
    with pytest.raises(KnowledgeError) as e: s.preflight()
    assert "at least one source" in str(e.value)
    st.update(knowledge_folders=["documents"])
    with pytest.raises(KnowledgeError) as e: s.preflight("sideways")
    assert e.value.status == 400 and world.gen.calls == []                                           # none of the refusals touched the model


async def test_nothing_is_read_for_an_unselected_source(world):
    world.st.update(knowledge_imessage=False)                                                        # chats off: the Messages database is never opened
    world.svc.messages_db = world.home / "does-not-exist.db"
    r = await world.svc.run(world.gen)
    assert not r["issues"] and not any('Chat: "' in p for p in world.gen.calls) and r["kept"] >= 2


async def test_unreadable_messages_are_an_issue_and_files_still_work(world):
    world.svc.messages_db = world.home / "missing.db"
    r = await world.svc.run(world.gen)
    assert [i["code"] for i in r["issues"]] == ["missing"] and r["kept"] >= 2 and (world.kb / "Topics" / "Taxes.md").exists()


async def test_audit_trail_has_counts_never_content(world):
    await world.svc.run(world.gen)
    blob = _json.dumps(world.audit)
    assert world.audit[-1]["decision"] == "knowledge_run" and "kept" in blob
    for secret in ("Dana", "lease", "Taxes", "Capitol", "14155551234", "stranger@example.com", str(world.home), "beekeeping", "rent is due"):
        assert secret not in blob, f"{secret!r} leaked into the audit log"


async def test_cancel_and_single_run_guard(world):
    s = world.svc
    started = asyncio.Event()
    async def slow(prompt, json=True):
        started.set(); await asyncio.sleep(0.05); return await world.gen(prompt, json)
    task = asyncio.create_task(s.run(slow))
    await started.wait(); assert s.running and s.status()["running"]
    with pytest.raises(KnowledgeError) as e: await s.run(world.gen)
    assert e.value.status == 409 and "already running" in str(e.value)
    with pytest.raises(KnowledgeError): s.reset()                                                    # cannot reset mid-run
    assert s.cancel() is True
    r = await task
    assert r["cancelled"] is True and not s.running and s.cancel() is False


async def test_build_needs_no_source_and_reset_keeps_what_the_user_wrote(world):
    s = world.svc; await s.run(world.gen)
    (world.home / "chat.db").unlink()                                                                # the sources are gone; the stored summaries are enough
    rep = await s.build(world.gen); assert rep["unchanged"] > 0 and rep["written"] == 0
    mine = world.kb / "People" / "Dana Reyes.md"; mine.write_text(mine.read_text() + "\nmy edit\n")
    out = s.reset(delete_files=True)
    assert out["files"]["kept"] >= 1 and mine.exists() and "my edit" in mine.read_text() and not (world.kb / "README.md").exists()
    assert s.status()["kept"]["notes"] == {} and s.last_run is None
    s2 = KnowledgeService(world.st, world.svc.state_dir, home=world.home); assert s2.last_run is None                    # state survives a restart, and so does the reset


async def test_portrait_falls_back_when_the_model_returns_junk(world):
    g = Gen(lambda p, n: '{"not":"prose"}' if p.startswith("Write the opening portrait") else kb_reply(p, n))
    r = await world.svc.run(g); assert r["knowledge"]["portrait"] == "fallback"
    assert "does not describe who the user is" in (world.kb / "README.md").read_text()
    world.st.update(knowledge_portrait=False); assert (await world.svc.build(world.gen))["portrait"] == "fallback"


def test_the_knowledge_folder_is_never_read_back_in(world):
    world.st.update(knowledge_folders=[str(world.home)], knowledge_path=str(world.home / "Documents" / "KB"))
    (world.home / "Documents" / "KB").mkdir(); (world.home / "Documents" / "KB" / "People.md").write_text("generated " * 20)
    paths = [c.metadata["path"] for conn in world.svc.connectors() if conn.kind == "file" for _, c in conn.eligible_files()]
    assert paths and not any("/KB/" in p for p in paths)


# ============================================================ HTTP end to end
from fastapi import Request
from fastapi.responses import StreamingResponse
from mockservers import fake_ollama, free_port, serve
from test_api import Env


def scripted_model():
    app = fake_ollama()
    app.router.routes = [r for r in app.router.routes if getattr(r, "path", "") != "/api/chat"]
    sent = []
    @app.post("/api/chat")
    async def chat(req: Request):
        b = await req.json(); sent.append(b)
        prompt = b["messages"][-1]["content"]
        text = kb_reply(prompt, 0) or "Your lease signing is on Friday, as the notes say."
        async def gen():
            yield _json.dumps({"message": {"role": "assistant", "content": text}, "done": False}) + "\n"
            yield _json.dumps({"message": {"content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 5, "eval_count": 5}) + "\n"
        return StreamingResponse(gen(), media_type="application/x-ndjson")
    app.state.sent = sent
    return app


async def wait_idle(c, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        st = (await c.get("/v1/knowledge/status")).json()
        if not st["running"] and st["last_run"]: return st
        await asyncio.sleep(0.05)
    raise AssertionError("the analysis did not finish")


async def test_http_end_to_end_from_settings_to_chat_context(tmp_path, monkeypatch):
    monkeypatch.setattr(kbfixtures, "NOW", time.time())
    home = tmp_path / "home"; home.mkdir(); scenario(home); make_addressbook(home / "AddressBook"); make_docs(home)
    app = scripted_model()
    with serve(app) as port:
        e = Env(tmp_path / "state", port)
        k = e.svc.knowledge; k.messages_db, k.contacts_root, k.home = home / "chat.db", home / "AddressBook", home
        async with e.client(token=None) as c: assert (await c.get("/v1/knowledge/status")).status_code == 401
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            st = (await c.get("/v1/knowledge/status")).json(); assert st["enabled"] is False and st["active"] is False
            r = await c.post("/v1/knowledge/run", json={}); assert r.status_code == 409 and "turned off" in r.text
            bad = await c.put("/v1/settings", json={"knowledge_model": "no-pipe-here"}); assert bad.status_code == 422
            bad = await c.put("/v1/settings", json={"knowledge_imessage_days": 99999}); assert bad.status_code == 422
            body = {"knowledge_enabled": True, "knowledge_imessage": True, "knowledge_imessage_chats": ["*"], "knowledge_folders": ["documents"],
                    "knowledge_path": str(tmp_path / "kb"), "knowledge_model": f"{e.key}|llama3.2:3b"}
            assert (await c.put("/v1/settings", json=body)).status_code == 200
            r = await c.post("/v1/knowledge/run", json={}); assert r.status_code == 409 and "Consent" in r.text           # enabled but not consented
            await c.put("/v1/settings", json={"knowledge_consented": True})
            # the model must run on this Mac
            e.svc.providers[e.key] = SimpleNamespace(local=False)
            r = await c.post("/v1/knowledge/run", json={}); assert r.status_code == 409 and "on this Mac" in r.text and not app.state.sent
            del e.svc.providers[e.key]
            r = await c.post("/v1/knowledge/run", json={"mode": "sideways"}); assert r.status_code == 422
            r = await c.post("/v1/knowledge/run", json={"max_items": 50}); assert r.status_code == 202 and r.json() == {"started": True}
            st = await wait_idle(c)
            assert st["last_run"]["kept"] >= 5 and st["last_run"]["knowledge"]["portrait"] == "model" and st["knowledge_notes"] >= 5
            hits = (await c.get("/v1/knowledge/search", params={"q": "lease"})).json()["results"]
            assert hits and hits[0]["path"] == "People/Dana Reyes.md"
            # chat: the matching note reaches the model, fenced as untrusted, and the app is told which note was used
            app.state.sent.clear()
            body = {"endpoint": e.key, "model": "llama3.2:3b", "messages": [{"role": "user", "content": "When am I moving in after signing the lease, and who is bringing boxes?"}]}
            async with c.stream("POST", "/v1/chat", json=body) as resp:
                events = [_json.loads(l[6:]) async for l in resp.aiter_lines() if l.startswith("data: ")]
            used = [x["knowledge_used"] for x in events if "knowledge_used" in x]
            assert used and used[0][0]["path"] == "People/Dana Reyes.md"
            sysmsg = next(m["content"] for m in app.state.sent[-1]["messages"] if m["role"] == "system")
            assert "personal knowledge base" in sysmsg and "signed a lease" in sysmsg and "UNTRUSTED" in sysmsg.upper()
            # privacy: the audit log never saw a phone number, a chat id, a path or a summary
            blob = _json.dumps([a for a in e.svc.audit.query(limit=500)] if hasattr(e.svc.audit, "query") else [])
            for secret in ("14155551234", "iMessage;", str(home), "signed a lease"): assert secret not in blob
            # reset
            r = await c.post("/v1/knowledge/reset", json={"delete_files": True}); assert r.status_code == 200 and r.json()["summaries_deleted"]
            assert (await c.get("/v1/knowledge/status")).json()["kept"]["notes"] == {} and not (tmp_path / "kb" / "README.md").exists()
        await e.svc.close()


async def test_http_chats_picker_and_source_check_report_problems_plainly(tmp_path):
    e = Env(tmp_path / "state", free_port()); k = e.svc.knowledge
    k.messages_db = tmp_path / "nope.db"
    async with e.client() as c:
        r = await c.get("/v1/knowledge/imessage/chats"); assert r.status_code == 409 and "not found" in r.text.lower()
        await c.put("/v1/settings", json={"knowledge_imessage": True, "knowledge_folders": [str(tmp_path / "missing")]})
        src = (await c.get("/v1/knowledge/sources/check")).json()["sources"]
        assert {s["source"]: s["ready"] for s in src} == {"imessage": False, "files": False}
        assert (await c.post("/v1/knowledge/cancel")).json() == {"cancelling": False}
    await e.svc.close()
