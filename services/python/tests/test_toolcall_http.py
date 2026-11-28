"""The real /v1/chat route end to end over SSE: capability detection -> the right protocol for each model -> a real MCP server really runs the tool -> the answer.
The engine is a local stand-in that speaks Ollama's wire format and decides only from what the request shows it; one model declares tool support, one does not."""
import json, sys
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from mockservers import serve
from test_api import Env
from test_mcp_resilience import SERVER, calls


def engine(seen, shows):
    app = FastAPI()
    @app.get("/api/version")
    def version(): return {"version": "0.9"}
    @app.get("/api/tags")
    def tags(): return {"models": [{"model": "tooly:4b", "name": "tooly:4b", "details": {}}, {"model": "plain:4b", "name": "plain:4b", "details": {}}]}
    @app.post("/api/show")
    async def show(req: Request):
        m = (await req.json())["model"]; shows.append(m)
        return {"capabilities": ["completion", "tools"] if m == "tooly:4b" else ["completion"], "model_info": {}}
    @app.post("/api/chat")
    async def chat(req: Request):
        b = await req.json(); seen.append(b); msgs = b["messages"]
        tool_msgs = [m for m in msgs if m["role"] == "tool"]; results = [m for m in msgs if m["role"] == "user" and m["content"].startswith("[Tool result]")]
        async def gen():
            def line(**m): return json.dumps({"message": {"role": "assistant", **m}, "done": False}) + "\n"
            if b.get("tools"):                                                                         # native: pick the function from the tools array it was given
                fn = next(t["function"]["name"] for t in b["tools"] if "echo" in t["function"]["name"])
                if not tool_msgs: yield line(content="", tool_calls=[{"function": {"name": fn, "arguments": {"text": "hello from the model"}}}])
                else: yield line(content="The tool said: " + tool_msgs[-1]["content"].split("hello from the model")[0][-0:] + "hello from the model")
            else:                                                                                       # text: read the tool line from the system prompt
                sysm = msgs[0]["content"] if msgs[0]["role"] == "system" else ""
                name = next((l[2:].split("(")[0] for l in sysm.splitlines() if l.startswith("- ") and "echo" in l), None)
                if name is None: yield line(content="Hello!")                                          # nothing to call: just answer
                elif not results: yield line(content=f'<tool name="{name}">{{"text": "hello from the model"}}</tool>')
                else: yield line(content="The tool said: hello from the model")
            yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 9, "eval_count": 3}) + "\n"
        return StreamingResponse(gen(), media_type="application/x-ndjson")
    return app


async def sse(c, body):
    async with c.stream("POST", "/v1/chat", json=body) as r:
        return [json.loads(l[6:]) async for l in r.aiter_lines() if l.startswith("data: ")]


async def setup(e, tmp_path):
    await e.svc.mcp.save("res", {"command": sys.executable, "args": [SERVER], "env": {"FAKE_STATE": str(tmp_path / "fake_state.json")}})
    e.svc.mcp.approve("res"); await e.svc.mcp.connect("res"); e.svc.mcp.trust_tool("res", "echo")


@pytest.mark.parametrize("model,native", [("tooly:4b", True), ("plain:4b", False)])
async def test_each_model_gets_the_protocol_it_supports_and_the_tool_really_runs(tmp_path, model, native):
    seen, shows = [], []
    with serve(engine(seen, shows)) as port:
        e = Env(tmp_path, port)
        async with e.client() as c:
            await c.post("/v1/providers/scan"); await setup(e, tmp_path)
            try:
                ev = await sse(c, {"endpoint": e.key, "model": model, "messages": [{"role": "user", "content": "please echo hello from the model"}]})
            finally: await e.svc.mcp.close()
    assert "hello from the model" in "".join(x.get("delta", "") for x in ev) and ev[-1].get("done")
    assert calls(tmp_path)["echo"] == 1                                                                # the MCP server really ran it, once
    assert bool(seen[0].get("tools")) is native and (not native or any(t["function"]["name"] == "res__echo" for t in seen[0]["tools"]))
    assert [x["tool"]["status"] for x in ev if "tool" in x and x["tool"].get("name") == "res.echo"] == ["running", "done"]
    rows = e.svc.mcp.trace.entries(limit=500)
    assert next(r for r in rows if r["kind"] == "offered")["mode"] == ("native" if native else "text")
    assert [r["kind"] for r in rows if r["kind"] in ("model_requested", "validated", "executing", "executed")] == ["model_requested", "validated", "executing", "executed"]
    assert all(r["executed"] is False for r in rows if r["kind"] != "executed")
    assert shows.count(model) == 1                                                                      # one capability probe for the model, nothing else


async def test_no_capability_probe_and_no_tool_machinery_when_no_mcp_server_is_connected(tmp_path):
    seen, shows = [], []
    with serve(engine(seen, shows)) as port:
        e = Env(tmp_path, port)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            ev = await sse(c, {"endpoint": e.key, "model": "tooly:4b", "messages": [{"role": "user", "content": "hello"}]})
    assert ev[-1].get("done") and shows == [] and not seen[0].get("tools") and e.svc.mcp.trace.entries() == []


async def test_forcing_text_mode_overrides_a_models_declared_tool_support(tmp_path):
    seen, shows = [], []
    with serve(engine(seen, shows)) as port:
        e = Env(tmp_path, port)
        async with e.client() as c:
            await c.post("/v1/providers/scan"); await setup(e, tmp_path)
            await c.put("/v1/settings", json={"mcp_tool_mode": "text"})
            try: ev = await sse(c, {"endpoint": e.key, "model": "tooly:4b", "messages": [{"role": "user", "content": "please echo hello from the model"}]})
            finally: await e.svc.mcp.close()
    assert not seen[0].get("tools") and calls(tmp_path)["echo"] == 1 and "hello from the model" in "".join(x.get("delta", "") for x in ev) and shows == []
