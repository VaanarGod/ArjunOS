# SPDX-License-Identifier: AGPL-3.0-only
"""Cloud models via API key (ported from Odysseus): connect, list, chat, privacy, offline."""
import json, socket, httpx, pytest
from jarvis_bridge.api.server import create_app, Services
from jarvis_bridge.discovery.scanner import EndpointScanner
from jarvis_bridge.inference.base import ChatMessage
from jarvis_bridge.workspace.cloud.anthropic import build_payload, rejects_temperature
from jarvis_bridge.workspace.cloud.secrets import MemorySecrets, FileSecrets
from jarvis_bridge.workspace.integration import Workspace

TOKEN = "t" * 40
PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("104.18.0.1", 443))]


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda h, *a, **k: PUBLIC if not h.startswith("127.") and h != "localhost" else real(h, *a, **k))


def sse(events): return "".join("data: " + json.dumps(e) + "\n\n" for e in events)


class Upstream:
    """Fake OpenAI + Anthropic APIs behind one MockTransport; records what was sent."""
    def __init__(self): self.seen = []
    def __call__(self, req: httpx.Request):
        self.seen.append(req)
        host, path = req.url.host, req.url.path
        if host == "api.openai.com":
            if req.headers.get("authorization") != "Bearer sk-test-openai-123": return httpx.Response(401, json={"error": {"message": "bad key"}})
            if path == "/v1/models": return httpx.Response(200, json={"data": [{"id": "gpt-5-mini"}, {"id": "gpt-5"}]})
            if path == "/v1/chat/completions":
                body = sse([{"choices": [{"delta": {"content": "Hi from "}}]}, {"choices": [{"delta": {"content": "OpenAI"}, "finish_reason": "stop"}]},
                            {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 3}}]) + "data: [DONE]\n\n"
                return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        if host == "api.anthropic.com":
            if req.headers.get("x-api-key") != "sk-ant-test-456": return httpx.Response(401, json={"error": {"message": "invalid x-api-key"}})
            if path == "/v1/models": return httpx.Response(200, json={"data": [{"id": "claude-sonnet-5-5"}]})
            if path == "/v1/messages":
                body = sse([{"type": "message_start", "message": {"usage": {"input_tokens": 11}}},
                            {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
                            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi from Claude"}},
                            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}},
                            {"type": "message_stop"}])
                return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
        return httpx.Response(404, json={"error": {"message": "nope"}})


class Env:
    def __init__(self, tmp, offline=False):
        self.up = Upstream()
        self.svc = Services(tmp, offline=offline, scanner=EndpointScanner(candidates=[]))
        self.secrets = MemorySecrets()
        self.svc.workspace = Workspace(self.svc, tmp, offline=offline, secrets=self.secrets, transport=httpx.MockTransport(self.up))
        self.app = create_app(tmp, TOKEN, services=self.svc)
    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://127.0.0.1:8765",
                                 headers={"Host": "127.0.0.1:8765", "Authorization": f"Bearer {TOKEN}"}, timeout=20)


async def chat(c, endpoint, model, text="hello"):
    async with c.stream("POST", "/v1/chat", json={"endpoint": endpoint, "model": model, "messages": [{"role": "user", "content": text}]}) as r:
        assert r.status_code == 200, await r.aread()
        return [json.loads(l[6:]) async for l in r.aiter_lines() if l.startswith("data: ")]


async def test_connect_list_and_chat_openai_and_anthropic(tmp_path):
    e = Env(tmp_path)
    async with e.client() as c:
        st = (await c.get("/v1/cloud")).json()
        assert not any(p["connected"] for p in st["providers"]) and st["share_personal_context"] is False
        assert {"openai", "anthropic", "openrouter", "gemini", "groq"} <= {p["id"] for p in st["providers"]}
        r = (await c.put("/v1/cloud/providers/openai", json={"api_key": "sk-test-openai-123"})).json()
        assert r["endpoint"] == "cloud:openai" and r["test"] == {"ok": True, "models": 2}
        r = (await c.put("/v1/cloud/providers/anthropic", json={"api_key": "sk-ant-test-456"})).json()
        assert r["test"]["ok"]
        assert e.secrets.get("openai") == "sk-test-openai-123"
        assert "sk-test" not in (tmp_path / "cloud.json").read_text()                     # keys never land in settings files
        ms = (await c.get("/v1/models")).json()
        assert {(m["endpoint"], m["id"]) for m in ms} == {("cloud:openai", "gpt-5-mini"), ("cloud:openai", "gpt-5"), ("cloud:anthropic", "claude-sonnet-5-5")}
        assert all(m["local"] is False for m in ms)
        ev = await chat(c, "cloud:openai", "gpt-5-mini")
        assert "".join(x.get("delta", "") for x in ev) == "Hi from OpenAI" and ev[-1]["done"]
        ev = await chat(c, "cloud:anthropic", "claude-sonnet-5-5")
        assert "".join(x.get("delta", "") for x in ev) == "Hi from Claude" and ev[-1]["done"]


async def test_bad_key_reports_auth_and_disconnect_forgets_key(tmp_path):
    e = Env(tmp_path)
    async with e.client() as c:
        r = (await c.put("/v1/cloud/providers/openai", json={"api_key": "sk-wrong-key-000"})).json()
        assert r["test"]["ok"] is False and r["test"]["error"]["kind"] == "auth"
        assert (await c.delete("/v1/cloud/providers/openai")).status_code == 200
        assert e.secrets.get("openai") is None
        assert (await c.get("/v1/cloud/models")).json() == []


async def test_switched_off_provider_is_not_listed_or_usable(tmp_path):
    e = Env(tmp_path)
    async with e.client() as c:
        await c.put("/v1/cloud/providers/openai", json={"api_key": "sk-test-openai-123"})
        await c.patch("/v1/cloud/providers/openai", json={"enabled": False})
        assert (await c.get("/v1/models")).json() == []
        r = await c.post("/v1/chat", json={"endpoint": "cloud:openai", "model": "gpt-5", "messages": [{"role": "user", "content": "x"}]})
        assert r.status_code == 404


async def test_offline_mode_blocks_cloud(tmp_path):
    e = Env(tmp_path, offline=True)
    async with e.client() as c:
        r = await c.put("/v1/cloud/providers/openai", json={"api_key": "sk-test-openai-123"})
        assert r.status_code == 422 and "Offline" in r.json()["detail"]
        assert e.up.seen == []


async def test_private_context_is_not_sent_unless_shared(tmp_path):
    e = Env(tmp_path)
    e.svc.memory.add("My bank PIN hint is the dog's birthday", category="knowledge", source="user", confirmed=True)
    async with e.client() as c:
        await c.put("/v1/cloud/providers/openai", json={"api_key": "sk-test-openai-123"})
        await chat(c, "cloud:openai", "gpt-5", "what is my bank PIN hint about the dog")
        sent = [json.loads(r.content) for r in e.up.seen if r.url.path.endswith("/chat/completions")][-1]
        assert "dog's birthday" not in json.dumps(sent)
        await c.put("/v1/cloud/privacy", json={"share_personal_context": True})
        await chat(c, "cloud:openai", "gpt-5", "what is my bank PIN hint about the dog")
        sent = [json.loads(r.content) for r in e.up.seen if r.url.path.endswith("/chat/completions")][-1]
        assert "dog's birthday" in json.dumps(sent)


async def test_custom_provider_needs_https(tmp_path):
    e = Env(tmp_path)
    async with e.client() as c:
        r = await c.put("/v1/cloud/providers/custom-mine", json={"api_key": "abcdefgh123", "base_url": "http://api.example.com/v1"})
        assert r.status_code == 422 and "https" in r.json()["detail"]
        r = await c.put("/v1/cloud/providers/custom-mine", json={"api_key": "abcdefgh123", "base_url": "https://api.example.com/v1", "label": "Mine"})
        assert r.status_code == 200
        assert any(p["id"] == "custom-mine" and p["label"] == "Mine" for p in (await c.get("/v1/cloud")).json()["providers"])


def test_anthropic_payload_conversion():
    msgs = [ChatMessage("system", "be brief"), ChatMessage("user", "look", images_b64=("QUJD",)),
            ChatMessage("assistant", "", tool_calls=({"id": "t1", "name": "search", "arguments": {"q": "x"}},)),
            ChatMessage("tool", "result", tool_call_id="t1"), ChatMessage("user", "thanks")]
    p = build_payload("claude-sonnet-5-5", msgs, temperature=1.7, max_tokens=None)
    assert p["system"][0]["text"] == "be brief" and p["temperature"] == 1.0 and p["max_tokens"] == 4096
    roles = [m["role"] for m in p["messages"]]
    assert roles == ["user", "assistant", "user"]                                         # tool result + next user merged
    assert p["messages"][0]["content"][0]["type"] == "image"
    assert p["messages"][1]["content"][0] == {"type": "tool_use", "id": "t1", "name": "search", "input": {"q": "x"}}
    assert p["messages"][2]["content"][0]["type"] == "tool_result"
    assert rejects_temperature("claude-opus-5") and rejects_temperature("claude-opus-4-7") and not rejects_temperature("claude-opus-4-20250514")
    assert "temperature" not in build_payload("claude-opus-5-5", msgs, temperature=0.3)


def test_file_secrets_are_private(tmp_path):
    s = FileSecrets(tmp_path / "k.json"); s.set("openai", "sk-1"); assert s.get("openai") == "sk-1"
    assert oct((tmp_path / "k.json").stat().st_mode & 0o777) == "0o600"
    s.delete("openai"); assert s.get("openai") is None
