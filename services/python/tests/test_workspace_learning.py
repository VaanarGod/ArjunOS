# SPDX-License-Identifier: AGPL-3.0-only
"""Automatic memory and self-improving skills (ported from Odysseus)."""
import json, httpx, pytest
from jarvis_bridge.api.server import create_app, Services
from jarvis_bridge.discovery.scanner import EndpointScanner
from jarvis_bridge.memory.store import MemoryStore
from jarvis_bridge.workspace.learning.memory import extract_and_store
from jarvis_bridge.workspace.learning.skills import SkillStore, maybe_extract_skill, review_and_improve, parse_run_verdict
from mockservers import serve, fake_ollama

TOKEN = "t" * 40


def scripted(*replies):
    calls = []
    async def llm(msgs):
        calls.append(msgs); return replies[min(len(calls) - 1, len(replies) - 1)]
    llm.calls = calls
    return llm


async def test_memory_needs_a_user_quote_and_skips_duplicates(tmp_path):
    mem = MemoryStore(tmp_path / "m.db")
    convo = [{"role": "user", "content": "I work as a nurse at St. Mary's and my daughter is named Ada."},
             {"role": "assistant", "content": "Nice to meet you! The user is a pilot."}]
    llm = scripted(json.dumps([
        {"text": "User works as a nurse at St. Mary's", "category": "fact", "evidence": "I work as a nurse at St. Mary's"},
        {"text": "User is a pilot", "category": "fact", "evidence": "The user is a pilot"},          # assistant's words: rejected
    ]))
    added = await extract_and_store(mem, llm, convo)
    assert [m.content for m in added] == ["User works as a nurse at St. Mary's"]
    assert added[0].status == "inferred" and added[0].source == "agent"
    again = await extract_and_store(mem, llm, convo)
    assert again == []                                                                               # duplicate


async def test_memory_skips_small_talk_without_a_model_call(tmp_path):
    mem = MemoryStore(tmp_path / "m.db"); llm = scripted("[]")
    assert await extract_and_store(mem, llm, [{"role": "user", "content": "what's 2+2?"}, {"role": "assistant", "content": "4"}]) == []
    assert llm.calls == []


async def test_preferences_wait_for_confirmation(tmp_path):
    mem = MemoryStore(tmp_path / "m.db")
    llm = scripted(json.dumps([{"text": "User prefers metric units", "category": "preference", "evidence": "I prefer metric units"}]))
    added = await extract_and_store(mem, llm, [{"role": "user", "content": "I prefer metric units always."}, {"role": "assistant", "content": "OK"}])
    assert added[0].status == "proposed"


async def test_secret_looking_facts_are_never_saved(tmp_path):
    mem = MemoryStore(tmp_path / "m.db")
    llm = scripted(json.dumps([{"text": "User's API key is sk-abcdefghijklmnopqrstuvwx1234", "category": "fact", "evidence": "I have a key sk-abcdefghijklmnopqrstuvwx1234"}]))
    assert await extract_and_store(mem, llm, [{"role": "user", "content": "I have a key sk-abcdefghijklmnopqrstuvwx1234"}, {"role": "assistant", "content": "ok"}]) == []


SKILL_JSON = json.dumps({"title": "Convert HEIC photos to JPEG", "problem": "Photos from iPhone are HEIC", "solution": "Use sips",
                         "steps": ["List the .heic files", "Run sips -s format jpeg in.heic --out out.jpg", "Check the output opens"],
                         "tags": ["photos", "heic", "jpeg", "sips"], "confidence": 0.9})


async def test_skill_learned_only_after_complex_runs(tmp_path):
    st = SkillStore(tmp_path / "skills")
    convo = [{"role": "user", "content": "convert my heic photos"}, {"role": "assistant", "content": "done with sips"}]
    assert await maybe_extract_skill(st, scripted(SKILL_JSON), convo, rounds=1, tool_count=1) is None
    sk = await maybe_extract_skill(st, scripted(SKILL_JSON), convo, rounds=2, tool_count=3)
    assert sk["name"] == "convert-heic-photos-to-jpeg" and sk["status"] == "draft"
    assert (tmp_path / "skills" / "general" / "convert-heic-photos-to-jpeg" / "SKILL.md").read_text().startswith("---\nname: convert-heic-photos-to-jpeg")
    assert await maybe_extract_skill(st, scripted("null"), convo, rounds=2, tool_count=3) is None
    assert await maybe_extract_skill(st, scripted(json.dumps({"title": "x", "steps": ["a"], "confidence": 0.3})), convo, rounds=2, tool_count=3) is None
    assert [s["name"] for s in st.relevant("please convert these heic photos to jpeg")] == ["convert-heic-photos-to-jpeg"]
    assert st.relevant("what's the weather") == []


async def test_skill_review_publishes_or_rewrites(tmp_path):
    st = SkillStore(tmp_path / "skills")
    await maybe_extract_skill(st, scripted(SKILL_JSON), [{"role": "user", "content": "x"}], rounds=2, tool_count=2)
    name = "convert-heic-photos-to-jpeg"
    v = await review_and_improve(st, scripted('<think>hmm</think>{"verdict":"pass","confidence":0.9,"summary":"worked","issues":[]}'), name, "convert", "t")
    assert v["verdict"] == "pass" and st.get(name).status == "published" and st.get(name).confidence >= 0.85
    fixed = st.markdown(name).replace("Check the output opens", "Open out.jpg in Preview to confirm it converted")
    v = await review_and_improve(st, scripted('{"verdict":"needs_work","confidence":0.7,"summary":"vague check","issues":["step 3 vague"]}', fixed), name, "convert", "t")
    assert v["verdict"] == "improved" and "Preview" in st.markdown(name)
    assert (tmp_path / "skills" / "general" / name / "SKILL.prev.md").exists()
    rec = next(s for s in st.load_all() if s["name"] == name)
    assert rec["improvements"] == 1 and rec["audit_verdict"] == "improved"


def test_verdict_parser_tolerates_noise():
    assert parse_run_verdict('blah {"a":1} then {"verdict": "fail", "confidence": 2, "issues": ["x"]}')["confidence"] == 1.0
    assert parse_run_verdict("The verdict: needs_work because…")["verdict"] == "needs_work"
    assert parse_run_verdict("no idea") is None


async def test_chat_route_injects_skills_and_learns_in_background(tmp_path):
    with serve(fake_ollama()) as port:
        svc = Services(tmp_path, scanner=EndpointScanner(candidates=[("Ollama", f"http://127.0.0.1:{port}")]))
        app = create_app(tmp_path, TOKEN, services=svc)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765",
                                     headers={"Host": "127.0.0.1:8765", "Authorization": f"Bearer {TOKEN}"}, timeout=20) as c:
            await c.post("/v1/providers/scan")
            r = await c.post("/v1/skills", json={"title": "Plan a trip itinerary", "when_to_use": "trip itinerary planning",
                                                 "steps": ["Ask dates", "List places", "Draft a day-by-day plan"], "tags": ["trip", "itinerary"]})
            assert r.status_code == 200 and r.json()["status"] == "published"
            seen = []
            orig = svc.workspace.learning.after_chat
            def spy(stream, model, messages, reply, **kw): seen.append((messages, reply, kw)); return orig(stream, model, messages, reply, **kw)
            svc.workspace.learning.after_chat = spy
            body = {"endpoint": f"127.0.0.1:{port}", "model": "llama3.2:3b", "messages": [{"role": "user", "content": "help me plan a trip itinerary for Rome"}]}
            async with c.stream("POST", "/v1/chat", json=body) as resp:
                [l async for l in resp.aiter_lines()]
            msgs, reply, kw = seen[0]
            assert "Plan a trip itinerary" in msgs[0].content and kw["used"] == ["plan-a-trip-itinerary"]
            assert reply == "Hello from mock Ollama"
            await svc.workspace.learning.drain()
            assert (await c.get("/v1/skills")).json()["skills"][0]["uses"] == 1
            assert (await c.put("/v1/learning", json={"use_skills": False})).json()["use_skills"] is False
            seen.clear()
            async with c.stream("POST", "/v1/chat", json=body) as resp:
                [l async for l in resp.aiter_lines()]
            assert seen[0][2]["used"] == []
            r = await c.get("/v1/skills/plan-a-trip-itinerary"); assert r.json()["markdown"].startswith("---")
            assert (await c.patch("/v1/skills/plan-a-trip-itinerary", json={"status": "disabled"})).json()["status"] == "disabled"
            assert (await c.delete("/v1/skills/plan-a-trip-itinerary")).status_code == 200
