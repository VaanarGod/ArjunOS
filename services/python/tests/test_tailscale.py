# SPDX-License-Identifier: Apache-2.0
"""Tailscale on the Mac: detection, status parsing, start-at-launch without duplicates, fixed commands with approvals."""
import asyncio, json
import pytest
from jarvis_bridge.security.policy import PolicyEngine
from jarvis_bridge.workspace.tailscale import Tailscale

STATUS = {"BackendState": "Running", "Self": {"Online": True, "TailscaleIPs": ["100.64.0.5"], "DNSName": "mac.tail1.ts.net."},
          "CurrentTailnet": {"Name": "me@example"}, "Peer": {"k": {"HostName": "iphone", "DNSName": "iphone.tail1.ts.net.", "OS": "iOS", "Online": True, "TailscaleIPs": ["100.64.0.9"]}}}


class Fake:
    def __init__(self, running=True, state=STATUS): self.calls, self.running, self.state = [], running, state
    def __call__(self, argv, timeout):
        self.calls.append(argv)
        if argv[0] == "/usr/bin/pgrep": return (0, "123\n") if self.running and argv[-1] == "Tailscale" else (1, "")
        if argv[1:] == ["status", "--json"]: return 0, json.dumps(self.state)
        if argv[0] == "/usr/bin/open": self.running = True; return 0, ""
        return 0, "ok"


def make(tmp_path, run, installed=True, policy=None):
    app = tmp_path / "Tailscale.app"
    if installed: app.mkdir(exist_ok=True)
    cli = tmp_path / "ts"; cli.write_text(""); cli.chmod(0o755)
    return Tailscale(tmp_path, policy, run=run, which=lambda n: None, app_paths=(app,), cli_paths=(str(cli),) if installed else (), platform="darwin")


def test_status_parsing(tmp_path):
    s = make(tmp_path, Fake()).status_sync()
    assert s["state"] == "connected" and s["ips"] == ["100.64.0.5"] and s["dns_name"] == "mac.tail1.ts.net" and s["peers"][0]["name"] == "iphone"
    s = make(tmp_path, Fake(state={"BackendState": "NeedsLogin"})).status_sync()
    assert s["state"] == "needs_login"


def test_not_installed(tmp_path):
    s = make(tmp_path, Fake(), installed=False).status_sync()
    assert not s["installed"] and s["state"] == "not_installed"
    assert asyncio.run(make(tmp_path, Fake(), installed=False).autostart_now())["result"] == "not_installed"


def test_autostart_never_starts_twice(tmp_path):
    f = Fake(running=True)
    assert asyncio.run(make(tmp_path, f).autostart_now())["result"] == "already_running"
    assert not any(a[0] == "/usr/bin/open" for a in f.calls)
    f = Fake(running=False); ts = make(tmp_path, f)
    async def both(): return await asyncio.gather(ts.autostart_now(), ts.autostart_now())
    res = asyncio.run(both())
    assert sorted(r["result"] for r in res) == ["already_running", "started"]
    assert sum(1 for a in f.calls if a[0] == "/usr/bin/open") == 1
    ts.configure(False)
    assert asyncio.run(make(tmp_path, Fake(running=False)).autostart_now())["result"] == "off"        # setting is saved


def test_system_changing_commands_need_approval(tmp_path):
    pol = PolicyEngine(); f = Fake(); ts = make(tmp_path, f, policy=pol)
    assert all(c["command"] for c in ts.catalog())
    r = asyncio.run(ts.run("status")); assert r["ok"] and r["command"].endswith("ts status")
    r = asyncio.run(ts.run("down")); assert r["needs_approval"] and not any(a[1:] == ["down"] for a in f.calls)
    pol.resolve(r["approval_id"], True)
    r2 = asyncio.run(ts.run("down", approval_id=r["approval_id"])); assert r2["ok"]
    with pytest.raises(PermissionError): asyncio.run(ts.run("down", approval_id=r["approval_id"]))     # single use
    with pytest.raises(ValueError): asyncio.run(ts.run("ping", peer="; rm -rf /"))                       # only known devices
    assert asyncio.run(ts.run("ping", peer="iphone"))["command"].endswith("ping --c 3 iphone")
    with pytest.raises(KeyError): asyncio.run(ts.run("sh"))
