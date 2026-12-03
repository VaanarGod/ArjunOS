#!/usr/bin/env python3
"""Generate API contract fixtures from the REAL bridge app (mock Ollama backend) for the Swift tests.
   python scripts/gen_fixtures.py [--check]   (--check exits 1 if committed fixtures are stale)"""
import asyncio, json, sys, tempfile
import os
os.environ.setdefault("JARVIS_MCP_SECRETS", "memory")      # never touch the real Keychain while generating fixtures
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "services/python/src"), str(ROOT / "services/python/tests")]
import httpx
from jarvis_bridge.api.server import create_app, Services
from jarvis_bridge.discovery.scanner import EndpointScanner
from jarvis_bridge.security.policy import ActionRequest
from mockservers import serve, fake_ollama
from test_mcp import SERVER as FAKE_MCP
from test_websearch import PAGE
from jarvis_bridge.tools.websearch import DuckDuckGoSearch
from jarvis_bridge.tools.sandbox import ShellSandbox
from jarvis_bridge.tools.shell import ShellRunner
import ipaddress

OUT = ROOT / "apps/macos/Tests/JarvisCoreTests/Fixtures"
TOKEN = "f" * 40

def stable(o):
    """Replace volatile values (ids, timestamps, ports, latencies) so fixtures are deterministic."""
    if isinstance(o, dict):
        return {k: (0.0 if k in ("created", "last_seen", "ts", "latency_ms", "duration_s", "last_accessed", "score", "recency", "updated") and isinstance(v, (int, float)) and v is not None
                    else stable(v)) for k, v in o.items()}
    if isinstance(o, list): return [stable(x) for x in o]
    if isinstance(o, str):
        import re
        o = o.replace(sys.executable, "PYTHON").replace(FAKE_MCP, "FAKE_MCP.py")
        o = re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:PORT", o)
        o = re.sub(r"(mem|appr|task)_[0-9a-f]{8,}", r"\1_ID", o)
        return o
    return o

async def build() -> dict:
    out = {}
    with serve(fake_ollama()) as port, tempfile.TemporaryDirectory() as td:
        sc = EndpointScanner(candidates=[("Ollama", f"http://127.0.0.1:{port}")])
        ddg = DuckDuckGoSearch(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=PAGE)),
                               resolver=lambda h: [ipaddress.ip_address("52.149.246.39")])
        svc = Services(Path(td), scanner=sc, search=ddg); app = create_app(td, TOKEN, services=svc)
        key = f"127.0.0.1:{port}"
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:1",
                              headers={"Host": "127.0.0.1:1", "Authorization": f"Bearer {TOKEN}"}, timeout=20)
        async with c:
            out["health"] = (await c.get("/v1/health")).json(); out["health"]["pdf_support"] = True   # machine-independent
            await c.post("/v1/providers/scan")
            out["providers"] = (await c.get("/v1/providers")).json()
            out["models"] = (await c.get("/v1/models")).json()
            m = (await c.post("/v1/memory", json={"content": "prefers metric units", "category": "preference"})).json()
            await c.post(f"/v1/memory/{m['id']}/confirm")
            out["memory_search"] = (await c.get("/v1/memory/search", params={"q": "metric"})).json()
            out["memory_list"] = (await c.get("/v1/memory")).json()
            out["profile"] = (await c.put("/v1/profile", json={"call_me": "Arjun", "directness": "direct", "length": "brief", "onboarded": True,
                                                              "instructions": "Show code before explanations."})).json()
            svc.policy.authorize(ActionRequest(actor="agent", agent_id="research", tool_id="mcp:x/send", target="x", args={"to": "a@b.c", "n": 3, "ok": True}))
            out["approvals"] = (await c.get("/v1/approvals")).json()
            out["agent_tree"] = (await c.get("/v1/agents/tree")).json()
            await c.put("/v1/agents/research/models", json={"policy": "fixed", "models": [f"{key}|llama3.2:3b"]})
            out["agent_run"] = (await c.post("/v1/agents/research/run", json={"prompt": "hi"})).json()
            out["settings"] = (await c.put("/v1/settings", json={"web_search_consented": True})).json()
            async def events(text):
                async with c.stream("POST", "/v1/chat", json={"endpoint": key, "model": "llama3.2:3b", "messages": [{"role": "user", "content": text}]}) as r:
                    return [json.loads(l[6:]) async for l in r.aiter_lines() if l.startswith("data: ")]
            out["chat_events_search"] = await events("search for example domain")
            out["chat_events_memory"] = await events("remember that my cat is called Biscuit")
            out["file_extract"] = (await c.post("/v1/files/extract", content=b"Warranty: 36 months.\n", headers={"X-Filename": "manual.txt"})).json()
            async with c.stream("POST", "/v1/chat", json={"endpoint": key, "model": "llama3.2:3b", "messages": [{"role": "user", "content": "how long is the warranty?",
                    "attachments": [{"name": "manual.txt", "kind": "text", "text": "Warranty: 36 months."}]}]}) as r:
                out["chat_events_files"] = [json.loads(l[6:]) async for l in r.aiter_lines() if l.startswith("data: ")]
            await c.put("/v1/mcp/servers/files", json={"config": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"], "env": {"API_TOKEN": "x"}}})
            await c.put("/v1/mcp/servers/calc", json={"config": {"command": sys.executable, "args": [FAKE_MCP]}})
            await c.post("/v1/mcp/servers/calc/approve"); await c.post("/v1/mcp/servers/calc/connect")
            await c.post("/v1/mcp/servers/calc/tools/add/trust", json={"trusted": True})
            out["mcp_servers"] = (await c.get("/v1/mcp/servers")).json()
            # terminal tool events (echo needs no Node, so this is identical on every machine)
            runner = ShellRunner(ShellSandbox(Path(td) / "fixture-workspace", backend=None, node=None), svc.policy)
            shell_events = []
            runner.APPROVAL_WAIT = 10                                # safety net: never hang the generator
            async def approve_when_asked():
                while True:                                          # (an unrelated MCP approval is already pending above)
                    mine = [p for p in svc.policy.pending() if p.request.tool_id == "shell:run"]
                    if mine: svc.policy.resolve(mine[0].approval_id, True); return
                    await asyncio.sleep(0.01)
            approver = asyncio.create_task(approve_when_asked())
            await runner.run("echo hello", shell_events.append, 1); await approver
            out["chat_events_shell"] = shell_events
            st = (await c.get("/v1/shell/status")).json()          # machine-independent: this Mac's real paths are not fixtures
            st.update({"workspace": "WORKSPACE", "node": "/usr/local/bin/node", "sandbox": "seatbelt", "javascript_ready": True})
            out["shell_status"] = st
            # the page the user has open: what the app sends (field names) and what the bridge reports back
            from jarvis_bridge.api.server import PageIn
            from jarvis_bridge.chat.pagecontext import build_page_block
            sample = {"url": "https://shop.example.com/p/1", "title": "Example product", "status": "ready", "text": "Example product. $19.99. Ships free.",
                      "prices": [{"text": "$19.99", "label": "Price"}], "structured": [{"@type": "Product", "name": "Example product"}]}
            out["page_in_fields"] = sorted(PageIn.model_fields)
            out["chat_events_page"] = [{"page_used": build_page_block(sample, "price?", 16000).use.as_event()}, {"thinking": True}, {"ping": True},
                                       {"delta": "On the page: $19.99."}, {"done": True, "prompt_tokens": None, "completion_tokens": None}]
            # the 3D knowledge map: a real knowledge folder written by the real planner, read through the three read-only routes
            from jarvis_bridge.knowledge import kbvault
            from test_knowledge_graph import drafts as kb_drafts, T0 as KB_T0
            kb_root = Path(td) / "kb"; kbvault.publish(kb_root, kbvault.plan(kb_drafts(), portrait="The user keeps notes about friends and plans.", now=KB_T0 + 50 * 86400))
            (kb_root / "Mine.md").write_text("# Mine\n\nSee [[Alex Rivera|Alex]] and [[Nobody Here]] and Tom & Jerry. #ideas\n", encoding="utf-8")
            await c.put("/v1/settings", json={"knowledge_path": str(kb_root)})
            def scrub(o):                      # machine-specific values: the temp folder, file timestamps, the timestamp-derived version
                if isinstance(o, dict): return {k: ("KB_ROOT" if k == "root" else "VERSION" if k == "version" else 0.0 if k == "mtime" else scrub(v)) for k, v in o.items()}
                if isinstance(o, list): return [scrub(x) for x in o]
                return o
            async def kget(route, **params):          # a fixture must be a real answer: an error body would make a contract test fail for the wrong reason
                r = await c.get(route, params=params); assert r.status_code == 200, f"{route} {params} -> {r.status_code} {r.text}"; return scrub(r.json())
            g = await kget("/v1/knowledge/graph"); out["knowledge_graph"] = g
            out["knowledge_graph_unchanged"] = await kget("/v1/knowledge/graph", known=(await c.get("/v1/knowledge/graph")).json()["version"])
            out["knowledge_note"] = await kget("/v1/knowledge/note", path="Topics/Conversations.md")
            out["knowledge_note_yours"] = await kget("/v1/knowledge/note", path="Mine.md")
            out["knowledge_graph_search"] = await kget("/v1/knowledge/graph/search", q="birthday")
            out["semantic_status"] = (await c.get("/v1/semantic/status")).json()
            out["context_info"] = (await c.get("/v1/context", params={"endpoint": key, "model": "llama3.2:3b"})).json()
            # a YouTube transcript: the real fetch/parse code against a mocked youtube.com (no network)
            import functools
            from jarvis_bridge.api import server as srv
            from jarvis_bridge.chat import youtube as yt
            from test_youtube import yt_transport, PUBLIC
            real = srv.fetch_transcript
            srv.fetch_transcript = functools.partial(yt.fetch_transcript, transport=yt_transport(), resolver=PUBLIC)
            try:
                r = await c.post("/v1/youtube/transcript", json={"url": "https://youtu.be/dQw4w9WgXcQ", "consent": True})
                assert r.status_code == 200, r.text; out["youtube_transcript"] = r.json()
            finally: srv.fetch_transcript = real
            await c.put("/v1/settings", json={"youtube_consented": False})
            # Whisper installs: only ArjunOS's own folder, so the fixture is the same on every Mac
            stt = Path(td) / "models" / "stt"; stt.mkdir(parents=True, exist_ok=True); (stt / "ggml-base.en.bin").write_bytes(b"0" * 1000)
            wi = (await c.get("/v1/voice/whisper-installs")).json()
            wi["items"] = [{**i, "in_use": False} for i in wi["items"] if i["source"] == "ArjunOS"]   # in_use depends on this Mac's whisper-cli
            wi["counts"] = {"model": len(wi["items"])}; wi["total_bytes"] = sum(i["size"] for i in wi["items"])
            out["whisper_installs"] = json.loads(json.dumps(wi).replace(str(Path(td).resolve()), "STATE").replace(td, "STATE"))
            # Work → Meetings: a finished meeting as the bridge serves it (the job's output written in place; ids and times fixed)
            r = await c.post("/v1/meetings", json={"app": "Zoom"}); assert r.status_code == 201, r.text
            mt = r.json(); mdir = Path(mt["audio_dir"])
            (mdir / "transcript.json").write_text(json.dumps([{"start": 1.0, "end": 3.5, "speaker": "Others", "text": "Let's ship on Friday."},
                                                              {"start": 4.0, "end": 6.0, "speaker": "You", "text": "I'll send the notes."}]))
            (mdir / "summary.md").write_text("## Summary\nThe team agreed to ship on Friday.\n\n## Action items\n- [ ] You: send the notes")
            svc.workspace.meetings._update(mt["id"], status="done", title="Release sync", ended=mt["started"] + 754, duration=754, model="ollama|qwen3.5:2b", segments=2)
            def mscrub(o): return {**o, "id": "a1b2c3d4e5f6", "started": 1764540000.0, "ended": 1764540754.0}
            out["meetings"] = {"meetings": [mscrub(x) for x in (await c.get("/v1/meetings")).json()["meetings"]]}
            out["meeting"] = mscrub((await c.get(f"/v1/meetings/{mt['id']}")).json())
            out["meeting_started"] = mscrub({**mt, "audio_dir": "STATE/meetings/a1b2c3d4e5f6", "files": {k: f"STATE/meetings/a1b2c3d4e5f6/{k}.wav" for k in ("you", "others")}})
            r = await c.post(f"/v1/meetings/{mt['id']}/followups/saved", json={"items": [{"id": "a1", "title": "Send the notes", "due": "2025-12-02"}]})
            assert r.status_code == 200, r.text; out["meeting_followups"] = {**r.json(), "id": "a1b2c3d4e5f6"}
            await c.delete(f"/v1/meetings/{mt['id']}")
            dl = json.dumps((await c.get("/v1/downloads")).json())
            out["downloads"] = json.loads(dl.replace(str(Path(td).resolve()), "STATE").replace(td, "STATE"))
        await svc.close()
    return {k: stable(v) for k, v in out.items()}

def main():
    data = asyncio.run(build()); check = "--check" in sys.argv; stale = []
    OUT.mkdir(parents=True, exist_ok=True)
    for name, val in data.items():
        text = json.dumps(val, indent=2, sort_keys=True) + "\n"; p = OUT / f"{name}.json"
        if check:
            if not p.exists() or p.read_text() != text: stale.append(name)
        else: p.write_text(text)
    if check and stale: print("STALE fixtures:", ", ".join(stale)); sys.exit(1)
    print("fixtures ok" if check else f"wrote {len(data)} fixtures to {OUT}")

if __name__ == "__main__": main()
