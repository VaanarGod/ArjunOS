# SPDX-License-Identifier: AGPL-3.0-only
"""Remote access (ported from Odysseus companion/): host rules, hashed one-time tokens, chat-only listener."""
import json
import pytest
from fastapi.testclient import TestClient
from jarvis_bridge.inference.base import ChatChunk
from jarvis_bridge.workspace.companion.pairing import TokenStore, valid_client_host, pairing_url
from jarvis_bridge.workspace.companion.server import create_companion_app
from jarvis_bridge.workspace.companion.service import Companion


def test_host_rules_match_odysseus():
    for ok in ("192.168.1.20", "10.0.0.5", "100.101.102.103", "macbook", "tanish-mm.local", "127.0.0.1"):
        assert valid_client_host(ok), ok
    for bad in ("8.8.8.8", "evil.com", "134744072", "0x08080808", "xn--abc.local", "169.254.1.1", "", "a" * 300):
        assert not valid_client_host(bad), bad


def test_tokens_are_hashed_and_revocable(tmp_path):
    s = TokenStore(tmp_path / "t.json")
    row, raw = s.mint("Pixel")
    text = (tmp_path / "t.json").read_text()
    assert raw.startswith("arj_") and raw not in text and row["prefix"] == raw[:8] and "hash" not in row
    assert s.check(raw)["id"] == row["id"] and s.check(raw + "x") is None and s.check("nope") is None
    assert TokenStore(tmp_path / "t.json").check(raw)                      # survives a restart
    assert s.revoke(row["id"]) and s.check(raw) is None
    assert pairing_url("192.168.1.2", 8766, raw).endswith("/#t=" + raw)


class Prov:
    local = True
    def __init__(self): self.seen = None; self.opts = None
    async def list_models(self):
        class M: id = "llama3"; local = True
        return [M()]
    async def chat_stream(self, model, msgs, **o):
        self.seen = msgs; self.opts = o
        yield ChatChunk(delta="Hel"); yield ChatChunk(delta="lo"); yield ChatChunk(done=True)


class FakeWS:
    offline = False
    def __init__(self):
        self.prov = Prov(); self.audits = []; self.finished = []
        prov = self.prov
        class E: key = "ollama"; usable = True
        class Scanner:
            def endpoints(self): return [E()]
        class Svc:
            scanner = Scanner()
            def provider_for(self, key):
                if key != "ollama": raise KeyError(key)
                return prov
        self.svc = Svc()
    async def model_rows(self): return []
    def audit(self, **kw): self.audits.append(kw)
    def turn(self, key, stream, model, msgs):
        ws = self
        class T:
            messages = msgs
            def see(self, ev): pass
            def finish(self): ws.finished.append(model)
        return T()


def test_listener_is_chat_only_and_guarded(tmp_path):
    ws, store = FakeWS(), TokenStore(tmp_path / "t.json")
    _, raw = store.mint("Phone")
    c = TestClient(create_companion_app(ws, store), base_url="http://192.168.1.2:8766")
    H = {"Authorization": "Bearer " + raw}
    assert c.get("/").status_code == 200 and "Content-Security-Policy" in c.get("/").headers
    assert c.get("/api/companion/ping").status_code == 401
    assert c.get("/api/companion/ping", headers=H).json()["device"] == "Phone"
    assert c.get("/api/companion/ping", headers=H | {"Host": "evil.com"}).status_code == 421           # DNS rebinding
    assert c.get("/api/companion/ping", headers=H | {"Origin": "http://evil.com"}).status_code == 403
    assert c.get("/api/companion/models", headers=H).json()["models"][0]["ref"] == "ollama|llama3"
    r = c.post("/api/companion/chat", headers=H, json={"model": "ollama|llama3", "messages": [{"role": "user", "content": "hi"}]})
    evs = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    assert "".join(e.get("delta", "") for e in evs) == "Hello" and evs[-1] == {"done": True} and ws.finished == ["llama3"]
    assert c.post("/api/companion/chat", headers=H, json={"model": "ollama|x", "messages": [{"role": "system", "content": "x"}]}).status_code == 422
    assert ws.prov.opts == {} and ws.prov.seen[0].role == "user"                                        # a typed chat: unchanged
    c.post("/api/companion/chat", headers=H, json={"model": "ollama|llama3", "messages": [{"role": "user", "content": "hi"}], "voice": True})
    assert ws.prov.opts == {"think": False} and ws.prov.seen[0].role == "system" and "spoken" in ws.prov.seen[0].content
    import base64
    jpg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 64).decode()
    r = c.post("/api/companion/chat", headers=H, json={"model": "ollama|llama3", "voice": True, "messages": [{"role": "user", "content": "what is this?", "images": [jpg]}]})
    assert r.status_code == 200 and ws.prov.seen[-1].images_b64 == (jpg,)                               # a photo goes to the model with the question
    bad = base64.b64encode(b"<svg onload=x>" + b"\x00" * 30).decode()
    assert c.post("/api/companion/chat", headers=H, json={"model": "ollama|llama3", "messages": [{"role": "user", "content": "x", "images": [bad]}]}).status_code == 422
    assert c.post("/api/companion/chat", headers=H, json={"model": "ollama|llama3", "messages": [{"role": "user", "content": "x", "images": [jpg] * 5}]}).status_code == 422
    assert c.post("/api/companion/chat", headers=H, json={"model": "ollama|llama3", "messages": [{"role": "user", "content": "x", "images": [jpg] * 3},
                                                                                                {"role": "user", "content": "y", "images": [jpg] * 2}]}).status_code == 413
    for p in ("/v1/chat", "/v1/computer/status", "/v1/mail/messages", "/v1/files/extract"):
        assert c.get(p, headers=H).status_code == 404                                                  # nothing else is exposed


def test_failed_logins_are_throttled(tmp_path):
    c = TestClient(create_companion_app(FakeWS(), TokenStore(tmp_path / "t.json")), base_url="http://192.168.1.2:8766")
    codes = [c.get("/api/companion/ping", headers={"Authorization": "Bearer arj_wrongwrongwrongwrongwrong"}).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[-1] == 429


async def test_service_turns_on_pairs_and_revokes(tmp_path):
    started = []
    class Srv:
        def __init__(self, app, host, port): self.host, self.port = host, port
        async def start(self): started.append((self.host, self.port))
        async def stop(self): started.append("stopped")
    ws = FakeWS()
    comp = Companion(ws, tmp_path, server_factory=Srv, addresses=lambda: ["192.168.1.2", "100.90.1.1"])
    assert not comp.enabled and comp.status()["running"] is False
    st = await comp.configure(True, 8770)
    assert st["running"] and started == [("0.0.0.0", 8770)] and st["addresses"][1]["tailscale"]
    p = comp.pair("iPhone", "100.90.1.1")
    assert p["url"] == f"http://100.90.1.1:8770/#t={p['token']}" and comp.status()["devices"][0]["name"] == "iPhone"
    assert comp.revoke(p["device"]["id"]) and not comp.tokens.check(p["token"])
    await Companion(ws, tmp_path, server_factory=Srv, addresses=lambda: []).startup()                # remembered across restarts
    assert started[-1] == ("0.0.0.0", 8770)
    await comp.configure(False)
    assert "stopped" in started and not comp.enabled
    assert {a["decision"] for a in ws.audits} >= {"remote_access_on", "remote_device_paired", "remote_device_removed", "remote_access_off"}


async def test_real_listener_starts_and_stops(tmp_path):
    import httpx, socket
    from jarvis_bridge.workspace.companion.server import _QuietServer
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = _QuietServer(create_companion_app(FakeWS(), TokenStore(tmp_path / "t.json")), "127.0.0.1", port)
    await srv.start()
    async with httpx.AsyncClient() as c:
        assert (await c.get(f"http://127.0.0.1:{port}/api/companion/ping")).status_code == 401
    await srv.stop()
    assert srv.task.done()
