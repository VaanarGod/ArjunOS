"""The initial integration test from the task: the REAL open-meteo-mcp-server, started exactly as configured

    {"command": "npx", "args": ["-y", "open-meteo-mcp-server"]}

and driven through the real MCPManager (discovery, policy and approvals, execution) and the real chat orchestrator, for "the current weather in Cary, North Carolina".

Two honest limits. (1) The model is a test double that decides only from what it is shown (see test_toolcall_flow.py): no real language model ran. (2) The server's
upstream HTTP calls go to a local stand-in (tests/open_meteo_stub.py) through the server's own OPEN_METEO_*_API_URL settings, so the test needs no internet and the
temperature (21.4) is a value only a real tool result could contain. The stand-in records every request, so each test can prove what the model's calls really caused.

Skipped when npx or the npm registry is unavailable (the reason is printed)."""
import asyncio, json, os, re, shutil
import pytest
from open_meteo_stub import Stub
from jarvis_bridge.chat.orchestrator import run_chat
from jarvis_bridge.inference.base import ChatMessage
from jarvis_bridge.mcp.bridge import tool_id
from jarvis_bridge.mcp.client import MCPError
from jarvis_bridge.mcp.manager import MCPManager
from jarvis_bridge.security.audit import AuditLog
from jarvis_bridge.security.policy import PolicyEngine
from test_orchestrator import make
from test_toolcall_flow import CARY, Scripted, pick_native, says, small_model_native, small_model_text, tool_messages, users_results

pytestmark = pytest.mark.skipif(shutil.which("npx") is None, reason="npx is not installed")
NPM_HINTS = ("npm error", "ENOTFOUND", "EAI_AGAIN", "ECONNREFUSED", "SELF_SIGNED", "E404", "ETIMEDOUT", "not found")


def server_env(stub):
    env = {"OPEN_METEO_API_URL": stub.url, "OPEN_METEO_GEOCODING_API_URL": stub.url}
    for k in ("NPM_CONFIG_USERCONFIG", "NODE_EXTRA_CA_CERTS", "HTTPS_PROXY", "HTTP_PROXY"):      # what a person behind a proxy would put in the server's env too
        if os.environ.get(k): env[k] = os.environ[k]
    return env


async def start(tmp_path, stub, *, trust=True):
    m = MCPManager(tmp_path / "mcp", PolicyEngine(AuditLog()), state_file=tmp_path / "state.json")
    m.APPROVAL_WAIT = 20.0
    await m.save("open-meteo", {"command": "npx", "args": ["-y", "open-meteo-mcp-server"], "env": server_env(stub)})
    m.approve("open-meteo")
    try: await m.connect("open-meteo")
    except MCPError as e:
        await m.close()
        if any(h in str(e) for h in NPM_HINTS): pytest.skip(f"the real server could not be started here: {str(e)[:300]}")
        raise
    if trust:
        for sp in m.catalog.specs(): m.trust_tool("open-meteo", sp.name)
    return m


async def approver(m, answer: bool):
    while True:
        for p in m.policy.pending(): m.policy.resolve(p.approval_id, answer)
        await asyncio.sleep(0.02)


async def chat(tmp_path, m, policy, *, mode, text=CARY):
    svc, _ = make(tmp_path / "chat", consent=False, mcp_tool_mode=mode)
    svc.mcp = m
    model = Scripted(policy)
    return svc, model, [e async for e in run_chat(model, "m", [ChatMessage("user", text)], svc)]


async def test_discovery_keeps_every_description_and_complete_schema_from_the_real_server(tmp_path):
    stub = Stub(); m = await start(tmp_path, stub)
    try:
        specs = m.catalog.specs()
        assert len(specs) == 17 and {"geocoding", "weather_forecast", "elevation"} <= {s.name for s in specs}
        wf = next(s for s in specs if s.name == "weather_forecast")
        assert len(json.dumps(wf.input_schema)) > 10_000 and wf.input_schema["required"] == ["latitude", "longitude"] and len(wf.description) > 100      # nothing shortened
        assert "geocoding" in m.catalog.instructions("open-meteo")                                                                                        # the server's own guidance, kept
        st = m.status()[0]
        assert st["state"] == "ready" and st["alive"] is True and "geocoding" in st["instructions"]
        kinds = [e["kind"] for e in m.trace.entries()]
        assert "server_connected" in kinds and "tools_discovered" in kinds
        disc = next(e for e in m.trace.entries() if e["kind"] == "tools_discovered")
        assert len(disc["tools"]) == 17 and max(t["schema_chars"] for t in disc["tools"]) > 10_000
    finally:
        await m.close(); stub.stop()


@pytest.mark.parametrize("mode,policy", [("native", small_model_native), ("text", small_model_text)])
async def test_current_weather_in_cary_is_answered_from_the_real_servers_real_responses(tmp_path, mode, policy):
    stub = Stub(); m = await start(tmp_path, stub)
    try:
        svc, model, ev = await chat(tmp_path, m, policy, mode=mode)
        assert "21.4°C" in says(ev) and ev[-1].get("done")                                              # the answer contains a value only the tool result held
        paths = [r["path"] for r in stub.requests]
        assert paths == ["/v1/search", "/v1/forecast"]                                                 # the server really made exactly the two upstream calls the model's calls required
        assert stub.requests[0]["query"]["name"] == "Cary"          # the lookup only knows bare names; the state picks among the results
        assert stub.requests[1]["query"]["latitude"] == "35.79154" and stub.requests[1]["query"]["longitude"] == "-78.78112" and stub.requests[1]["query"]["current"].startswith("temperature_2m")
        rows = m.trace.entries(limit=2000)
        ex = [r for r in rows if r["kind"] == "executed"]
        assert [(r["name"], r["status"], r["executed"], r["ok"]) for r in ex] == [("open-meteo.geocoding", "done", True, True), ("open-meteo.weather_forecast", "done", True, True)]
        assert '"temperature_2m":21.4' in ex[1]["result"] and "Cary" in ex[0]["result"]                  # the complete real response is in the log
        used = {r["name"] for r in rows if r["kind"] == "model_requested"}
        expected = {"open-meteo__geocoding", "open-meteo__weather_forecast"} if mode == "native" else {"open-meteo.geocoding", "open-meteo.weather_forecast"}
        assert used == expected                                                                          # what the model WROTE (native function names, or the qualified names)
        assert any(e["tool"]["status"] == "done" for e in ev if "tool" in e and e["tool"].get("name", "").startswith("open-meteo."))
        audited = m.policy.audit.query(tool_id=tool_id("open-meteo", "weather_forecast"))
        assert audited and any(a["outcome"] == "ok" for a in audited)                                    # the app's own audit log recorded the real execution, separately from the trace
    finally:
        await m.close(); stub.stop()


async def test_an_untrusted_tool_waits_for_the_users_approval_and_a_denial_means_it_never_runs(tmp_path):
    stub = Stub(); m = await start(tmp_path, stub, trust=False)
    try:
        t = asyncio.create_task(approver(m, True))
        svc, model, ev = await chat(tmp_path / "yes", m, small_model_native, mode="native")
        t.cancel()
        assert "21.4°C" in says(ev) and any("approval" in e for e in ev)                               # it asked, was approved, then ran
        n_before = len(stub.requests)
        t = asyncio.create_task(approver(m, False))
        def asks_once(msgs, extra):
            if not tool_messages(msgs): return [{"id": "c1", "name": "open-meteo__geocoding", "arguments": {"name": "Cary"}}]
            return "The lookup was not allowed."
        svc, model, ev = await chat(tmp_path / "no", m, asks_once, mode="native")
        t.cancel()
        assert len(stub.requests) == n_before                                                          # the server was never even called
        assert "denied" in tool_messages(model.sent[1][0])[0].content.lower() and "not allowed" in says(ev)
        denied = [r for r in m.trace.entries(limit=2000) if r["kind"] == "executed" and r["status"] == "denied"]
        assert denied and denied[0]["executed"] is False                                                # the log says plainly: asked, not executed
    finally:
        await m.close(); stub.stop()


async def test_invalid_arguments_never_reach_the_real_server(tmp_path):
    stub = Stub(); m = await start(tmp_path, stub)
    try:
        def policy(msgs, extra):
            n = len(tool_messages(msgs))
            wx = pick_native(extra.get("tools") or [], "weather forecast", requires=("latitude", "longitude"))
            if n == 0: return [{"id": "c1", "name": wx["name"], "arguments": {"latitude": 35.79, "longitude": -78.78, "hourly": ["definitely_not_a_variable"]}}]
            if n == 1: return [{"id": "c2", "name": wx["name"], "arguments": {"latitude": 35.79, "longitude": -78.78, "current": ["temperature_2m"]}}]
            return "Done."
        svc, model, ev = await chat(tmp_path, m, policy, mode="native")
        told = tool_messages(model.sent[1][0])[0].content
        assert "was NOT run" in told and "allowed values" in told and "temperature_2m" in told
        assert [r["path"] for r in stub.requests] == ["/v1/forecast"] and stub.requests[0]["query"]["current"].startswith("temperature_2m")     # only the corrected call got through
        kinds = [r["kind"] for r in m.trace.entries(limit=2000) if r["kind"] in ("rejected", "executed")]
        assert kinds == ["rejected", "executed"]
    finally:
        await m.close(); stub.stop()


async def test_when_the_real_server_reports_a_failure_the_model_gets_the_failure_and_no_result_is_invented(tmp_path):
    stub = Stub(fail_forecast=True); m = await start(tmp_path, stub)
    try:
        def policy(msgs, extra):
            if len(tool_messages(msgs)) < 2: return small_model_native(msgs, extra)
            return "I could not get the weather: the forecast service failed."
        svc, model, ev = await chat(tmp_path, m, policy, mode="native")
        told = tool_messages(model.sent[2][0])[-1].content
        assert "did NOT run successfully" in told and "Do not invent a result" in told and "21.4" not in told
        ex = [r for r in m.trace.entries(limit=2000) if r["kind"] == "executed"]
        assert ex[1]["executed"] is True and ex[1]["ok"] is False and ex[1]["status"] == "error"      # it DID run (the server was called) and the server reported an error
        assert "21.4" not in says(ev) and "failed" in says(ev)
    finally:
        await m.close(); stub.stop()


async def test_a_text_model_that_only_describes_a_call_causes_no_server_request(tmp_path):
    stub = Stub(); m = await start(tmp_path, stub)
    try:
        svc, model, ev = await chat(tmp_path, m, lambda msgs, extra: "I checked open-meteo.weather_forecast and it is 21.4°C in Cary.", mode="text")
        assert stub.requests == [] and not [r for r in m.trace.entries(limit=2000) if r["kind"] == "executed"]
        assert "21.4" in says(ev)                                                                      # (that is the model's own claim; the log shows nothing ran behind it)
    finally:
        await m.close(); stub.stop()


async def test_the_prompt_a_small_model_sees_is_small_even_though_the_server_publishes_112000_characters(tmp_path):
    stub = Stub(); m = await start(tmp_path, stub)
    try:
        svc, model, ev = await chat(tmp_path / "t", m, lambda msgs, extra: "hi", mode="text")
        assert len(model.sent[0][0][0].content) < 9000
        svc, model, ev = await chat(tmp_path / "n", m, lambda msgs, extra: "hi", mode="native")
        assert len(json.dumps(model.sent[0][1]["tools"])) <= 3600
    finally:
        await m.close(); stub.stop()


# ====================================================================== the self-test command (what you run on your machine with your own model)
def ollama_standing_in(policy):
    """An Ollama-format engine whose model is one of the schema-driven doubles from test_toolcall_flow."""
    import json as _j
    from types import SimpleNamespace as NS
    from fastapi import FastAPI, Request
    from fastapi.responses import StreamingResponse
    app = FastAPI()
    @app.get("/api/version")
    def version(): return {"version": "0.9"}
    @app.post("/api/show")
    async def show(req: Request): return {"capabilities": ["completion", "tools"]}
    @app.post("/api/chat")
    async def chat(req: Request):
        b = await req.json()
        msgs = [NS(role=m["role"], content=m.get("content", ""), tool_calls=m.get("tool_calls", ())) for m in b["messages"]]
        out = policy(msgs, {"tools": b.get("tools")})
        async def gen():
            if isinstance(out, list): yield _j.dumps({"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in out]}, "done": False}) + "\n"
            else: yield _j.dumps({"message": {"role": "assistant", "content": out}, "done": False}) + "\n"
            yield _j.dumps({"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 5, "eval_count": 5}) + "\n"
        return StreamingResponse(gen(), media_type="application/x-ndjson")
    return app


def native_only_policy(msgs, extra):
    # the same schema-driven model as test_toolcall_flow, adapted to messages that carry role "tool" results
    from test_toolcall_flow import small_model_native
    return small_model_native(msgs, extra)


async def test_the_selftest_command_passes_every_check_with_a_stand_in_model_and_exposes_a_model_that_never_uses_a_tool(tmp_path, capsys):
    from mockservers import serve
    from jarvis_bridge.toolcall import selftest
    stub = Stub()
    try:
        with serve(ollama_standing_in(native_only_policy)) as port:
            rc = await asyncio.to_thread(selftest.main, ["--model", "tooly:4b", "--endpoint", f"http://127.0.0.1:{port}", "--api-url", stub.url])
        out = capsys.readouterr().out
        if rc == 2 and any(h in out for h in NPM_HINTS): pytest.skip("the real server could not be started here: " + out[-300:])
        assert rc == 0, out
        for name in ("discovered", "offered", "requested", "valid", "executed", "grounded"): assert f"PASS  {name}" in out
        assert "protocol chosen = NATIVE" in out and "EXECUTED     open-meteo.geocoding" in out and "EXECUTED     open-meteo.weather_forecast" in out and "21.4" in out
        assert [r["path"] for r in stub.requests] == ["/v1/search", "/v1/forecast"]
        stub2 = Stub()
        with serve(ollama_standing_in(lambda msgs, extra: "It is 21.4 degrees and sunny in Cary.")) as port:      # a model that answers from "memory" and never calls a tool
            rc2 = await asyncio.to_thread(selftest.main, ["--model", "liar:4b", "--endpoint", f"http://127.0.0.1:{port}", "--api-url", stub2.url])
        out2 = capsys.readouterr().out
        assert rc2 == 1 and "FAIL  executed" in out2 and "FAIL  grounded" in out2 and "PASS  requested" not in out2 and stub2.requests == []
        stub2.stop()
    finally: stub.stop()


def test_the_judge_cannot_be_fooled_by_an_answer_that_merely_sounds_right():
    from jarvis_bridge.toolcall.selftest import judge
    row = lambda seq, kind, **kw: {"seq": seq, "kind": kind, "executed": kw.pop("executed", False), **kw}
    ran = [row(1, "tools_discovered"), row(2, "offered"), row(3, "model_requested"), row(4, "validated", ok=True), row(5, "executed", executed=True, ok=True, result='{"temp": 21.4}')]
    assert judge(ran, "It is 21.4 degrees.", "weather?")["grounded"] is True
    assert judge(ran, "It is warm.", "weather?")["grounded"] is False                              # nothing from the result
    early = [row(1, "model_output", raw="It is 21.4 degrees.")] + ran
    assert judge(early, "It is 21.4 degrees.", "weather?")["grounded"] is False                     # it answered before any tool ran
    never = [row(1, "tools_discovered"), row(2, "offered"), row(3, "model_output", raw="It is 21.4 degrees.")]
    j = judge(never, "It is 21.4 degrees.", "weather?")
    assert j["executed"] is False and j["grounded"] is False and j["requested"] is False
    failed = [row(1, "executed", executed=True, ok=False, result="error 500")]
    assert judge(failed, "error 500 happened", "q")["executed"] is False
