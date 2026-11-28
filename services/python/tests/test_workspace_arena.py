# SPDX-License-Identifier: AGPL-3.0-only
"""Personas, group chat / debate and side-by-side compare (ported from Odysseus)."""
import json, httpx
from jarvis_bridge.api.server import create_app, Services
from jarvis_bridge.discovery.scanner import EndpointScanner
from jarvis_bridge.workspace.arena.group import messages_for
from mockservers import serve, fake_ollama

TOKEN = "t" * 40


class Env:
    def __init__(self, tmp, port):
        self.svc = Services(tmp, scanner=EndpointScanner(candidates=[("Ollama", f"http://127.0.0.1:{port}")]))
        self.app = create_app(tmp, TOKEN, services=self.svc); self.ep = f"127.0.0.1:{port}"
    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://127.0.0.1:8765",
                                 headers={"Host": "127.0.0.1:8765", "Authorization": f"Bearer {TOKEN}"}, timeout=30)


async def events(c, path, body):
    async with c.stream("POST", path, json=body) as r:
        assert r.status_code == 200, await r.aread()
        return [json.loads(l[6:]) async for l in r.aiter_lines() if l.startswith("data: ")]


def test_group_messages_label_other_speakers():
    ps = [{"id": "p0", "name": "Ada"}, {"id": "p1", "name": "Bo"}]
    msgs = messages_for(ps[0], ps, [{"speaker": "user", "content": "Tabs or spaces?"}, {"speaker": "p1", "content": "Tabs."},
                                    {"speaker": "p0", "content": "Spaces."}])
    assert msgs[0].role == "system" and "group chat with Bo" in msgs[0].content
    assert msgs[1].role == "user" and msgs[1].content.endswith("[Bo]: Tabs.") and msgs[2].role == "assistant"




async def test_persona_prompt_reaches_the_model_and_notes_update(tmp_path):
    app = fake_ollama()
    with serve(app) as port:
        e = Env(tmp_path, port)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            p = (await c.post("/v1/personas", json={"name": "Captain Nemo", "system_prompt": "You are a terse submarine captain."})).json()
            await c.put("/v1/personas/active", json={"id": p["id"]})
            await events(c, "/v1/chat", {"endpoint": e.ep, "model": "llama3.2:3b", "messages": [{"role": "user", "content": "I'm Sam, your first mate."}]})
            await e.svc.workspace.learning.drain()
            first = app.state.s["chats"][0]["messages"][0]
            assert first["role"] == "system" and first["content"].startswith("Your name is Captain Nemo. You are a terse submarine captain.")
            notes_call = [ch for ch in app.state.s["chats"] if "continuity notes" in ch["messages"][0]["content"]]
            assert notes_call, "persona continuity notes were not updated in the background"
            got = next(x for x in (await c.get("/v1/personas")).json()["personas"] if x["id"] == p["id"])
            assert got["persona_memory"] == "Hello from mock Ollama"
            assert (await c.delete(f"/v1/personas/{p['id']}/memory")).status_code == 200
            await c.put("/v1/personas/active", json={"id": None})
            assert (await c.delete(f"/v1/personas/{p['id']}")).status_code == 200
            assert (await c.delete("/v1/personas/brainstorm")).status_code == 404


async def test_group_debate_round_robin_with_summary(tmp_path):
    app = fake_ollama()
    with serve(app) as port:
        e = Env(tmp_path, port)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            ref = f"{e.ep}|llama3.2:3b"
            ev = await events(c, "/v1/group", {"participants": [{"model": ref, "persona": "brainstorm"}, {"model": ref, "persona": "reason"}],
                                               "transcript": [{"speaker": "user", "content": "Should we colonise Mars?"}],
                                               "rounds": 2, "conclude": True})
            assert ev[0]["participants"][0]["name"] == "Brainstorm"
            done = [x for x in ev if x.get("done") and "speaker" in x]
            assert [d["speaker"] for d in done] == ["p0", "p1", "p0", "p1", "summary"]
            assert any(x.get("round") == 2 for x in ev) and ev[-1] == {"done": True}
            second = app.state.s["chats"][1]["messages"]                 # p1 saw p0's reply labelled with its name
            assert any(m["content"].endswith("[Brainstorm]: Hello from mock Ollama") for m in second if m["role"] == "user")
            assert app.state.s["chats"][0]["options"]["temperature"] == 0.9                # the persona's own temperature
            ev = await events(c, "/v1/group", {"participants": [{"model": ref}, {"model": ref}], "transcript": [{"speaker": "user", "content": "hi"}],
                                               "mode": "parallel"})
            assert ev[0]["participants"][0]["name"] != ev[0]["participants"][1]["name"]
            r = await c.post("/v1/group", json={"participants": [{"model": ref}], "transcript": []})
            assert r.status_code == 422


async def test_blind_compare_vote_reveal_scoreboard_and_synthesis(tmp_path):
    with serve(fake_ollama()) as port:
        e = Env(tmp_path, port)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            a, b = f"{e.ep}|llama3.2:3b", f"{e.ep}|qwen2.5-coder:7b"
            ev = await events(c, "/v1/compare", {"prompt": "Write a haiku", "models": [a, b]})
            cid = ev[0]["id"]
            assert all("model" not in x for x in ev)                                       # blind: no names until the vote
            texts = {}
            for x in ev:
                if "delta" in x: texts[x["slot"]] = texts.get(x["slot"], "") + x["delta"]
            assert texts == {0: "Hello from mock Ollama", 1: "Hello from mock Ollama"}
            assert sum(1 for x in ev if x.get("done") and "slot" in x) == 2
            v = (await c.post(f"/v1/compare/{cid}/vote", json={"slot": 0})).json()
            assert sorted(v["revealed"]) == sorted([a, b]) and v["winner"] == v["revealed"][0]
            assert (await c.post(f"/v1/compare/{cid}/vote", json={"slot": 1})).status_code == 409
            board = (await c.get("/v1/compare/scoreboard")).json()["models"]
            assert board[0]["model"] == v["winner"] and board[0]["wins"] == 1 and board[1]["losses"] == 1
            assert (await c.get("/v1/compare/history")).json()["comparisons"][0]["id"] == cid
            ev = await events(c, "/v1/compare/synthesize", {"model": a, "prompt": "Write a haiku", "answers": ["one", "two"]})
            assert "".join(x.get("delta", "") for x in ev) == "Hello from mock Ollama"
            ev = await events(c, "/v1/compare", {"prompt": "x", "models": [a, b], "blind": False, "parallel": False})
            assert [x["model"] for x in ev if x.get("start")] == [a, b]
            assert (await c.post("/v1/compare", json={"prompt": "x", "models": [a, "nope|m"]})).status_code == 404
