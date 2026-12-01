"""Servers that die, restart, change their tools or fail to start: what the manager and the tool-calling layer do about it. The server is a real stdio process
(tests/fake_mcp_resilient.py), so these are real process deaths and real notifications, not mocked calls."""
import asyncio, json, os, sys, time
from pathlib import Path
import pytest
from jarvis_bridge.mcp.client import MCPError, MCPTimeout
from jarvis_bridge.mcp.manager import MCPManager
from jarvis_bridge.security.audit import AuditLog
from jarvis_bridge.security.policy import PolicyEngine

SERVER = str(Path(__file__).parent / "fake_mcp_resilient.py")


async def make(tmp_path, *flags, trust=("echo", "read_flaky", "write_flaky", "grow", "die", "count", "extra"), connect=True, **extra):
    m = MCPManager(tmp_path / "mcp", PolicyEngine(AuditLog()), state_file=tmp_path / "state.json")
    m.APPROVAL_WAIT = 3.0
    await m.save("res", {"command": sys.executable, "args": [SERVER, *flags], "env": {"FAKE_STATE": str(tmp_path / "fake_state.json")}, **extra})
    m.approve("res")
    if connect:
        await m.connect("res")
        for t in trust: m.trust_tool("res", t) if any(sp.name == t for sp in m.catalog.specs()) else None
    return m

def launches(tmp_path): return json.loads((tmp_path / "fake_state.json").read_text())["launches"]
def calls(tmp_path): return json.loads((tmp_path / "fake_state.json").read_text())["calls"]
def kill(m): m.clients["res"]._t.proc.kill()
async def dead(m):
    for _ in range(100):
        if not m.clients["res"].alive: return True
        await asyncio.sleep(0.02)
    return False
ev = lambda e: None


async def test_the_servers_own_guidance_is_kept_and_shown_in_status(tmp_path):
    m = await make(tmp_path)
    try:
        assert m.catalog.instructions("res") == "Use echo for text. Always call grow before extra."
        assert m.status()[0]["instructions"].startswith("Use echo") and m.status()[0]["alive"] is True
    finally: await m.close()

async def test_a_server_that_died_between_calls_is_reconnected_before_the_next_call_is_sent(tmp_path):
    m = await make(tmp_path)
    try:
        kill(m); assert await dead(m)
        r = await m.call_ex("res.echo", {"text": "hi"}, ev)
        assert r.executed and r.ok and r.text == "hi" and launches(tmp_path) == 2
        kinds = [e["kind"] for e in m.trace.entries()]
        assert kinds.count("server_connected") == 2 and "server_reconnecting" in kinds
    finally: await m.close()

async def test_a_call_that_was_cut_off_is_not_repeated_for_a_tool_that_may_change_things(tmp_path):
    m = await make(tmp_path)
    try:
        r = await m.call_ex("res.write_flaky", {"text": "x"}, ev)
        assert r.executed and not r.ok and r.status == "lost" and "may or may not have run" in r.text
        assert calls(tmp_path)["write_flaky"] == 1                                    # sent once, never again behind the user's back
        assert (await m.call_ex("res.echo", {"text": "after"}, ev)).text == "after"   # and the next call works: the server came back
    finally: await m.close()

async def test_a_cut_off_read_only_call_is_repeated_once_after_reconnecting(tmp_path):
    m = await make(tmp_path)
    try:
        r = await m.call_ex("res.read_flaky", {"text": "data"}, ev)
        assert r.executed and r.ok and r.text == "data" and calls(tmp_path)["read_flaky"] == 2 and launches(tmp_path) == 2
        assert any(e["kind"] == "call_retried_after_reconnect" for e in m.trace.entries())
    finally: await m.close()

async def test_a_tool_that_always_kills_the_server_is_tried_once_and_reported(tmp_path):
    m = await make(tmp_path)
    try:
        r = await m.call_ex("res.die", {}, ev)
        assert r.status == "lost" and not r.ok and calls(tmp_path)["die"] == 1
    finally: await m.close()

async def test_the_supervisor_brings_back_a_crashed_server_by_itself(tmp_path):
    m = await make(tmp_path, keep_running=True)                                     # only servers that keep running; the others start on the next call
    try:
        m.start_supervisor(interval=0.05)
        kill(m); assert await dead(m)
        for _ in range(100):
            if m.clients["res"].alive and launches(tmp_path) >= 2: break
            await asyncio.sleep(0.05)
        assert m.clients["res"].alive and launches(tmp_path) == 2
        assert (await m.call_ex("res.echo", {"text": "back"}, ev)).text == "back"
    finally: await m.close()

async def test_a_server_the_user_disconnected_on_purpose_is_never_reconnected_behind_their_back(tmp_path):
    m = await make(tmp_path)
    try:
        m.start_supervisor(interval=0.05)
        await m.disconnect("res"); await asyncio.sleep(0.5)
        assert "res" not in m.clients and launches(tmp_path) == 1
        assert not (await m.call_ex("res.echo", {"text": "x"}, ev)).executed
        await m.connect("res"); assert m.clients["res"].alive                         # until they connect it again
    finally: await m.close()

async def test_a_server_that_cannot_start_is_retried_with_growing_pauses_not_in_a_loop(tmp_path):
    m = await make(tmp_path, connect=False)
    await m.save("res", {"command": "/nonexistent/server-binary", "args": []}); m.approve("res")
    try:
        m.start_supervisor(interval=0.02)
        await asyncio.sleep(0.6)
        r = m._retry["res"]
        assert r["attempts"] == 1 and r["delay"] == 10.0                              # one try, then a pause of 5 s (shown doubling for the next), not 30 tries in 0.6 s
        assert any(e["kind"] == "server_failed" for e in m.trace.entries())
    finally: await m.close()

async def test_a_tool_list_change_announced_by_the_server_is_picked_up_without_reconnecting(tmp_path):
    m = await make(tmp_path)
    try:
        assert "extra" not in [s.name for s in m.catalog.specs()]
        assert (await m.call_ex("res.grow", {}, ev)).ok
        for _ in range(100):
            if "extra" in [s.name for s in m.catalog.specs()]: break
            await asyncio.sleep(0.02)
        assert "extra" in [s.name for s in m.catalog.specs()] and launches(tmp_path) == 1
        ch = [e for e in m.trace.entries() if e["kind"] == "tools_changed"][-1]
        assert ch["added"] == ["extra"] and ch["removed"] == []
    finally: await m.close()

async def test_a_failed_start_says_what_the_server_itself_reported(tmp_path):
    m = await make(tmp_path, "--stderr-hang", connect=False)
    m.INIT_TIMEOUT_STDIO = 5.0                                     # 1 s was too short when the machine is busy: Python had not even printed the error yet
    try:
        with pytest.raises(MCPTimeout) as ei: await m.connect("res")
        assert "SELF_SIGNED_CERT_IN_CHAIN" in str(ei.value) and "The server said" in str(ei.value)
        assert "SELF_SIGNED_CERT_IN_CHAIN" in m.status()[0]["connection_error"]
    finally: await m.close()

async def test_two_servers_work_side_by_side_and_one_failing_does_not_affect_the_other(tmp_path):
    m = await make(tmp_path)
    try:
        await m.save("other", {"command": sys.executable, "args": [SERVER], "env": {"FAKE_STATE": str(tmp_path / "other_state.json")}}); m.approve("other"); await m.connect("other")
        assert {s.server for s in m.catalog.specs()} == {"res", "other"}
        m.clients["res"]._t.proc.kill(); assert await dead(m)
        m.trust_tool("other", "echo"); assert (await m.call_ex("other.echo", {"text": "still here"}, ev)).text == "still here"
        assert {s.server for s in m.catalog.specs()} == {"res", "other"}                            # the dead one is still offered from its cached tools ...
        assert (await m.call_ex("res.echo", {"text": "up again"}, ev)).text == "up again" and launches(tmp_path) == 2     # ... and started again by the call
    finally: await m.close()
