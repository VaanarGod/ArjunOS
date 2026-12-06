"""Crew round 32: quick jobs answered by the boss alone, saved agents as worker roles, workers that wait for an earlier
worker's result, JSON-forced planning, and a missing boss model replaced instead of failing."""
import asyncio, json
from jarvis_bridge.orchestration.crew import CrewConfig, CrewInput
from test_crew import BOSS, MINI, Machine, Team, engine, of, pdfs, rows, run_crew


class Recording(Team):
    def __init__(self, *a, **k):
        super().__init__(*a, **k); self.llm_opts = []
    async def llm(self, ref, msgs, **kw):
        self.llm_opts.append((msgs[0].content[:30], kw)); return await super().llm(ref, msgs, **kw)


async def test_a_quick_job_is_answered_by_the_boss_alone():
    m = Machine(32, 28); t = Recording(m, {"direct": True})
    t.workers["boss"] = ["Paris is the capital of France. " * 3]
    ev = await run_crew(engine(m, t), "What is the capital of France?", [], CrewConfig(BOSS))
    assert of(ev, "final")[0]["text"].startswith("Paris is the capital")
    assert not of(ev, "plan") and not of(ev, "result")                               # no workers were started
    assert any(e.get("agent") == "boss" for e in ev)                                  # the answer streamed into the boss's panel
    assert [c[0] for c in t.worker_calls] == ["boss"] and len(t.boss_calls) == 1      # one plan call + one answer: nothing else
    assert t.llm_opts[0][1] == {"json": True}                                          # the plan is asked for as JSON


async def test_direct_is_not_allowed_for_big_files_or_when_switched_off():
    m = Machine(32, 28); t = Team(m, {"direct": True})
    ev = await run_crew(engine(m, t), "Compare these.", pdfs(2, size=4000), CrewConfig(BOSS))
    assert of(ev, "plan") and len(of(ev, "result")) == 2                               # too much to read alone: workers read the files
    m = Machine(32, 28); t = Team(m, {"direct": True})
    ev = await run_crew(engine(m, t), "Quick one.", [], CrewConfig(BOSS, allow_direct=False))
    assert of(ev, "plan") and of(ev, "result")


async def test_a_failed_direct_answer_falls_back_to_workers():
    m = Machine(32, 28); t = Team(m, {"direct": True})
    t.workers["boss"] = [{"error": {"message": "model crashed"}}]
    ev = await run_crew(engine(m, t), "Quick one.", [], CrewConfig(BOSS))
    assert any("workers will do it" in n for n in of(ev, "notice"))
    assert of(ev, "plan") and of(ev, "final")


ROLES = [{"name": "Researcher", "description": "Finds facts", "instructions": "Always list sources.", "model": ""},
         {"name": "Writer", "description": "Writes", "instructions": "Short sentences.", "model": MINI}]

async def test_saved_agents_become_worker_roles_with_their_own_instructions_and_model():
    plan = {"subtasks": [{"title": "Find facts", "role": "researcher", "instructions": "Find the facts about tides."},
                         {"title": "Write it up", "role": "Writer", "instructions": "Write a short explainer.", "after": ["w1"]}]}
    m = Machine(32, 28); t = Recording(m, plan)
    ev = await run_crew(engine(m, t), "Explain tides for a child.", [], CrewConfig(BOSS, roles=ROLES))
    subs = of(ev, "plan")[0]["subtasks"]
    assert [s["role"] for s in subs] == ["Researcher", "Writer"] and subs[1]["after"] == ["w1"]
    assert subs[1]["model"] == MINI
    systems = {wid: msgs[0].content for wid, _ref, msgs, _p in t.worker_calls}
    assert "Your role: Researcher. Always list sources." in systems["w1"] and "Your role: Writer" in systems["w2"]


async def test_a_worker_waits_for_the_one_it_needs_and_gets_its_result():
    plan = {"subtasks": [{"title": "Research", "instructions": "Research tides."},
                         {"title": "Write", "instructions": "Write it up.", "after": ["w1", "w2", "w9"]}]}   # itself and unknown ids are dropped
    m = Machine(32, 28); t = Team(m, plan, workers={"w1": ["TIDES-FACT " * 30]})
    ev = await run_crew(engine(m, t), "Explain tides.", [], CrewConfig(BOSS))
    order = [c[0] for c in t.worker_calls]
    assert order.index("w1") < order.index("w2")
    w2_msgs = next(msgs for wid, _r, msgs, _p in t.worker_calls if wid == "w2")
    atts = [a for msg in w2_msgs for a in (msg.attachments or ())]
    assert any("TIDES-FACT" in a["text"] and a["name"].startswith("result of w1") for a in atts)
    assert of(ev, "plan")[0]["subtasks"][1]["after"] == ["w1"]


async def test_a_waiting_worker_still_runs_when_the_earlier_one_fails():
    plan = {"subtasks": [{"title": "A", "instructions": "do a"}, {"title": "B", "instructions": "do b", "after": ["w1"]}]}
    m = Machine(32, 28); t = Team(m, plan, workers={"w1": ["x", "x", "x"]})
    ev = await run_crew(engine(m, t), "job", [], CrewConfig(BOSS), user=lambda q: "skip")
    res = {r["id"]: r for r in of(ev, "result")}
    assert res["w1"].get("skipped") and res["w2"]["summary"]
    assert of(ev, "final")


async def test_a_missing_boss_model_is_replaced_by_the_strongest_local_model():
    m = Machine(32, 28); t = Team(m, {"subtasks": [{"title": "A", "instructions": "do a"}]})
    ev = await run_crew(engine(m, t), "job", [], CrewConfig("ol|gone:70b"))
    assert any("leads the crew instead" in n for n in of(ev, "notice"))
    assert of(ev, "start")[0]["boss"] == BOSS and of(ev, "final")
