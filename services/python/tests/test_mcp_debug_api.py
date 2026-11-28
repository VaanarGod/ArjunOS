"""The MCP debug endpoints and the tool-calling settings, through the real FastAPI app with a real stdio MCP server connected."""
import json, sys
import pytest
from test_computer import api
from test_mcp_resilience import SERVER
from jarvis_bridge.inference.base import Capabilities


async def connected(svc, tmp_path, name="res"):
    await svc.mcp.save(name, {"command": sys.executable, "args": [SERVER], "env": {"FAKE_STATE": str(tmp_path / "fs.json")}})
    svc.mcp.approve(name); await svc.mcp.connect(name)


async def test_tools_endpoint_returns_every_tool_with_its_complete_description_and_schema(tmp_path):
    svc, c = api(tmp_path)
    async with c:
        await connected(svc, tmp_path)
        try:
            body = (await c.get("/v1/mcp/tools")).json()
            s = body["servers"][0]
            assert s["server"] == "res" and s["instructions"].startswith("Use echo") and {t["qualified"] for t in s["tools"]} >= {"res.echo", "res.read_flaky"}
            t = next(t for t in s["tools"] if t["name"] == "read_flaky")
            assert t["input_schema"]["properties"]["text"] == {"type": "string"} and t["annotations"] == {"readOnlyHint": True} and len(t["schema_hash"]) == 12 and "dies on its first" in t["description"]
        finally: await svc.mcp.close()

async def test_preview_shows_exactly_what_a_model_would_be_given_and_logs_no_turn(tmp_path):
    svc, c = api(tmp_path)
    async with c:
        await connected(svc, tmp_path)
        try:
            before = len(svc.mcp.trace.entries())
            t = (await c.post("/v1/mcp/preview", json={"query": "echo some text", "mode": "text"})).json()
            assert "res.echo(" in t["prompt_block"] and t["mode"] == "text" and t["native_tools"] == [] and "res.echo" in t["with_cards"]
            n = (await c.post("/v1/mcp/preview", json={"query": "echo some text", "mode": "native", "budget": 3000})).json()
            assert n["native_tools"] and n["native_tools"][0]["type"] == "function" and n["budget"] == 3000
            assert len(svc.mcp.trace.entries()) == before                                # a preview is not a chat turn
            assert (await c.post("/v1/mcp/preview", json={"query": "x", "mode": "other"})).status_code == 422
            assert (await c.post("/v1/mcp/preview", json={"query": "x", "budget": 10})).status_code == 422
        finally: await svc.mcp.close()

async def test_trace_endpoint_lists_turns_and_entries_and_can_be_cleared(tmp_path):
    svc, c = api(tmp_path)
    async with c:
        svc.mcp.trace.log("offered", "t1", mode="text", query="q"); svc.mcp.trace.log("model_requested", "t1", name="a.b"); svc.mcp.trace.log("executed", "t1", executed=True, name="a.b", status="done", result="r")
        j = (await c.get("/v1/mcp/trace")).json()
        assert j["turns"][0]["requested"] == 1 and j["turns"][0]["executed"] == 1 and [e["kind"] for e in j["entries"]] == ["offered", "model_requested", "executed"]
        assert [e["kind"] for e in (await c.get("/v1/mcp/trace", params={"since": j["entries"][0]["seq"]})).json()["entries"]] == ["model_requested", "executed"]
        assert (await c.get("/v1/mcp/trace", params={"turn": "nope"})).json()["entries"] == []
        assert (await c.delete("/v1/mcp/trace")).json() == {"cleared": True} and (await c.get("/v1/mcp/trace")).json()["entries"] == []
    await svc.mcp.close()

async def test_the_trace_endpoints_need_the_token(tmp_path):
    svc, c = api(tmp_path)
    async with c:
        c.headers.pop("Authorization")
        for method, url in (("get", "/v1/mcp/tools"), ("get", "/v1/mcp/trace"), ("delete", "/v1/mcp/trace")):
            assert (await getattr(c, method)(url)).status_code in (401, 403)
        assert (await c.post("/v1/mcp/preview", json={"query": "x"})).status_code in (401, 403)

async def test_tool_calling_settings_are_validated_and_persist(tmp_path):
    svc, c = api(tmp_path)
    async with c:
        s = (await c.get("/v1/settings")).json()
        assert (s["mcp_tool_mode"], s["mcp_tool_budget_chars"], s["mcp_max_calls"], s["mcp_max_retries"], s["mcp_result_chars"], s["mcp_trace_to_file"]) == ("auto", 3600, 6, 2, 6000, False)
        assert (await c.put("/v1/settings", json={"mcp_tool_mode": "text", "mcp_tool_budget_chars": 2000, "mcp_max_calls": 3})).status_code == 200
        s = (await c.get("/v1/settings")).json(); assert s["mcp_tool_mode"] == "text" and s["mcp_tool_budget_chars"] == 2000 and s["mcp_max_calls"] == 3
        for bad in ({"mcp_tool_mode": "magic"}, {"mcp_tool_budget_chars": 100}, {"mcp_max_calls": 0}, {"mcp_max_retries": 99}, {"mcp_result_chars": 10}):
            assert (await c.put("/v1/settings", json=bad)).status_code == 422, bad

async def test_the_tool_support_probe_is_cached_and_failures_mean_unknown(tmp_path):
    svc, c = api(tmp_path)
    class P:
        n = 0
        async def model_capabilities(self, model): self.n += 1; return Capabilities(tools=True)
    p = P()
    assert await svc.tool_support(p, "http://e", "m") is True and await svc.tool_support(p, "http://e", "m") is True and p.n == 1
    assert await svc.tool_support(p, "http://e", "other") is True and p.n == 2
    class Bad:
        async def model_capabilities(self, model): raise RuntimeError("down")
    assert await svc.tool_support(Bad(), "http://e2", "m") is None
    assert await svc.tool_support(object(), "http://e3", "m") is None                       # a provider with no probe: unknown
    await svc.mcp.close()
