"""MCP credentials leave the server files: Keychain references on disk, values resolved only when the server starts."""
import json, os, stat, subprocess, sys
import pytest
from jarvis_bridge.mcp.manager import MCPManager
from jarvis_bridge.mcp.secrets import SecretVault, is_secret, MARK, default_store, SERVICE
from jarvis_bridge.security.audit import AuditLog
from jarvis_bridge.security.policy import PolicyEngine
from test_mcp import SERVER as FAKE_MCP


class Mem:
    def __init__(self): self.d, self.fail = {}, False
    def get(self, k): return self.d.get(k)
    def set(self, k, v):
        if self.fail: raise OSError("Keychain locked")
        self.d[k] = v
    def delete(self, k): self.d.pop(k, None)


def mgr(tmp_path, store):
    return MCPManager(tmp_path / "mcp", PolicyEngine(AuditLog()), state_file=tmp_path / "mcp_state.json", secrets=store)


def test_which_values_move():
    assert is_secret("GITHUB_TOKEN", "ghp_x") and is_secret("Authorization", "Bearer abc") and is_secret("X", "sk-ABCDEFGHIJKLMNOPQRSTUV123456")
    assert not is_secret("DEBUG", "1") and not is_secret("API_KEY", "") and not is_secret("API_KEY", MARK + "a/env/API_KEY")


async def test_save_moves_secrets_and_the_file_only_keeps_references(tmp_path):
    st = Mem(); m = mgr(tmp_path, st)
    e = await m.save("gh", {"command": sys.executable, "args": [FAKE_MCP], "env": {"GITHUB_TOKEN": "ghp_supersecret", "DEBUG": "1"}})
    disk = (tmp_path / "mcp/gh.json").read_text()
    assert "ghp_supersecret" not in disk and '"DEBUG": "1"' in disk and MARK + "gh/env/GITHUB_TOKEN" in disk
    assert st.d == {"gh/env/GITHUB_TOKEN": "ghp_supersecret"}
    s = next(x for x in m.status() if x["name"] == "gh")
    assert s["keychain_secrets"] == 1 and "ghp_supersecret" not in json.dumps(s)                # the app never sees the value
    assert not any("credential stored in this file" in w for w in e.warnings)
    stat_mode = stat.S_IMODE(os.stat(tmp_path / "mcp/gh.json").st_mode); assert stat_mode == 0o600


async def test_connect_resolves_the_secret_and_a_missing_one_is_a_clear_error(tmp_path):
    st = Mem(); m = mgr(tmp_path, st)
    await m.save("echo", {"command": sys.executable, "args": [FAKE_MCP], "env": {"API_KEY": "k-123"}})
    m.approve("echo")
    c = await m.connect("echo")
    assert c.spec.env["API_KEY"] == "k-123"                                                     # the real value reaches the process only
    await m.close()
    st.d.clear()
    with pytest.raises(Exception) as ex: await m.connect("echo")
    assert "missing from the Keychain" in str(ex.value)


async def test_approval_follows_the_secret_value(tmp_path):
    st = Mem(); m = mgr(tmp_path, st)
    cfg = {"command": sys.executable, "args": [FAKE_MCP], "env": {"API_KEY": "one"}}
    await m.save("s", cfg); m.approve("s"); assert m.get_entry("s").approved
    ref = json.loads((tmp_path / "mcp/s.json").read_text())
    await m.save("s", ref); assert m.get_entry("s").approved                                    # saving the references back changes nothing
    await m.save("s", {**cfg, "env": {"API_KEY": "two"}})
    assert not m.get_entry("s").approved and st.d["s/env/API_KEY"] == "two"                     # a new secret is a new thing to approve
    await m.save("s", {"command": sys.executable, "args": [FAKE_MCP]})
    assert st.d == {}                                                                           # a secret the file no longer uses is removed
    await m.save("t", {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer abc"}})
    await m.delete("t"); assert st.d == {}


async def test_migration_backs_up_keeps_approval_and_is_idempotent(tmp_path):
    d = tmp_path / "mcp"; d.mkdir()
    cfg = {"command": sys.executable, "args": [FAKE_MCP], "env": {"OPENAI_API_KEY": "sk-old"}}
    (d / "old.json").write_text(json.dumps(cfg))
    plain = mgr(tmp_path, None); plain.approve("old"); assert plain.get_entry("old").approved      # approved before this version
    st = Mem(); m = mgr(tmp_path, st)
    rep = m.migrate_secrets(backup_root=tmp_path)
    assert rep["files"] == 1 and rep["moved"] == 1 and "sk-old" not in (d / "old.json").read_text()
    bk = os.path.join(rep["backup"], "old.json")
    assert json.loads(open(bk).read()) == cfg and stat.S_IMODE(os.stat(bk).st_mode) == 0o600 and stat.S_IMODE(os.stat(rep["backup"]).st_mode) == 0o700
    assert m.get_entry("old").approved and st.d["old/env/OPENAI_API_KEY"] == "sk-old"
    assert m.migrate_secrets(backup_root=tmp_path)["files"] == 0                                  # nothing left to move


async def test_a_refusing_keychain_never_rewrites_the_file(tmp_path):
    st = Mem(); st.fail = True; m = mgr(tmp_path, st)
    with pytest.raises(Exception): await m.save("x", {"command": "echo", "env": {"TOKEN": "t"}})
    assert not (tmp_path / "mcp/x.json").exists()
    (tmp_path / "mcp/y.json").write_text(json.dumps({"command": "echo", "env": {"TOKEN": "t"}}))
    assert m.migrate_secrets(backup_root=tmp_path)["files"] == 0 and "t" in json.loads((tmp_path / "mcp/y.json").read_text())["env"]["TOKEN"]


def test_default_store_choice(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_MCP_SECRETS", "file")
    s = default_store(tmp_path); s.set("a/env/K", "v"); assert s.get("a/env/K") == "v"
    assert stat.S_IMODE(os.stat(tmp_path / "mcp_secrets.json").st_mode) == 0o600
    monkeypatch.setenv("JARVIS_MCP_SECRETS", "")
    ks = default_store(tmp_path)
    if sys.platform == "darwin": assert type(ks).__name__ == "KeychainSecrets" and ks.service == SERVICE      # constructed only; not written
