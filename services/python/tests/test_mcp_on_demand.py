"""MCP servers start when one of their tools is called and stop after an idle time; the model still sees their tools from a cache."""
import asyncio, json, sys
from pathlib import Path
from jarvis_bridge.mcp.manager import MCPManager, ConfigError, validate_config
from jarvis_bridge.security.audit import AuditLog
from jarvis_bridge.security.policy import PolicyEngine
import pytest

SERVER = str(Path(__file__).parent / "fake_mcp_resilient.py")
ev = lambda e: None


def manager(tmp_path):
    m = MCPManager(tmp_path / "mcp", PolicyEngine(AuditLog()), state_file=tmp_path / "state.json"); m.APPROVAL_WAIT = 3.0
    return m

def launches(tmp_path): return json.loads((tmp_path / "fake_state.json").read_text())["launches"]

async def setup(tmp_path, **extra):
    m = manager(tmp_path)
    await m.save("res", {"command": sys.executable, "args": [SERVER], "env": {"FAKE_STATE": str(tmp_path / "fake_state.json")}, **extra})
    m.approve("res"); return m


async def test_an_idle_server_is_stopped_but_its_tools_stay_visible_and_a_call_starts_it_again(tmp_path):
    m = await setup(tmp_path, idle_seconds=5)
    m.IDLE_SECONDS = 5
    try:
        await m.start_on_demand()                                        # tools unknown yet: started once to read them
        assert m.clients["res"].alive and launches(tmp_path) == 1
        m.trust_tool("res", "echo")
        m._idle["res"].cancel(); await m._idle_stop("res")               # what the idle timer does
        assert "res" not in m.clients
        assert "res.echo" in {s.qualified for s in m.catalog.specs()} and "res.echo" in m.describe()
        st = next(x for x in m.status() if x["name"] == "res")
        assert st["state"] == "sleeping" and any(t["name"] == "echo" for t in st["tools"])
        r = await m.call_ex("res.echo", {"text": "hi"}, ev)
        assert r.text == "hi" and launches(tmp_path) == 2 and "res" in m._idle            # started for the call, idle timer armed again
    finally: await m.close()


async def test_after_a_bridge_restart_cached_servers_are_not_started_until_used(tmp_path):
    m = await setup(tmp_path)
    await m.connect("res"); m.trust_tool("res", "echo"); await m.close()
    m2 = manager(tmp_path)
    try:
        await m2.start_on_demand(); m2.start_supervisor(interval=0.02); await asyncio.sleep(0.2)
        assert "res" not in m2.clients and launches(tmp_path) == 1
        assert (await m2.call_ex("res.echo", {"text": "later"}, ev)).text == "later"       # trust kept from before the restart: no approval prompt
        assert launches(tmp_path) == 2
    finally: await m2.close()


async def test_keep_running_servers_start_at_once_and_have_no_idle_timer(tmp_path):
    m = await setup(tmp_path, keep_running=True)
    try:
        await m.start_on_demand()
        assert m.clients["res"].alive and "res" not in m._idle
    finally: await m.close()


async def test_a_call_in_flight_is_never_cut_off_by_the_idle_stop(tmp_path):
    m = await setup(tmp_path)
    try:
        await m.connect("res"); m._busy["res"] = 1
        await m._idle_stop("res"); assert m.clients["res"].alive and "res" in m._idle
    finally: m._busy.clear(); await m.close()


async def test_editing_a_server_hides_its_cached_tools_until_approved_again(tmp_path):
    m = await setup(tmp_path)
    try:
        await m.connect("res"); await m._idle_stop("res")
        await m.save("res", {"command": sys.executable, "args": [SERVER, "--x"], "env": {"FAKE_STATE": str(tmp_path / "fake_state.json")}})
        assert not m.catalog.specs()
    finally: await m.close()


def test_new_config_keys_are_checked():
    base = {"command": "x"}
    validate_config({**base, "keep_running": True, "idle_seconds": 60})
    for bad in ({"keep_running": "yes"}, {"idle_seconds": 1}, {"idle_seconds": True}):
        with pytest.raises(ConfigError): validate_config({**base, **bad})
