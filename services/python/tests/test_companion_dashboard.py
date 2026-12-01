# SPDX-License-Identifier: AGPL-3.0-only
"""Phone dashboard endpoints: status, voice, agents/activity behind the Mac's share toggle, agent persona chat without tools."""
import json
from fastapi.testclient import TestClient
from jarvis_bridge.workspace.companion.pairing import TokenStore
from jarvis_bridge.workspace.companion.server import create_companion_app
from jarvis_bridge.voice.engines import VoiceError
from test_workspace_companion import FakeWS


class Voice:
    def status(self): return {"stt": {"active": "whisper"}, "tts": {"active": "apple"}}
    def transcribe(self, wav, engine=None):
        if not wav.startswith(b"RIFF"): raise VoiceError(415, "Send a WAV recording.")
        return {"text": "hello mac", "engine": "whisper", "via": "whisper.cpp", "seconds": 0.1}
    def speak(self, text): raise VoiceError(409, "No Piper voice is installed.")


class Specialists:
    def all(self): return [{"id": "ag1", "name": "Writer", "icon": "pencil", "description": "Writes", "system_prompt": "You write well."}]
    def get(self, aid): return self.all()[0] if aid == "ag1" else None


def make(tmp_path, share):
    ws = FakeWS()
    ws.svc.voice = Voice()
    class Studio: specialists = Specialists()
    ws.svc.studio = Studio()
    class Comp: share_activity = share
    ws.companion = Comp()
    store = TokenStore(tmp_path / "t.json"); _, raw = store.mint("iPhone")
    return ws, TestClient(create_companion_app(ws, store), base_url="http://100.100.1.2:8766"), {"Authorization": "Bearer " + raw}


def test_status_and_voice(tmp_path):
    ws, c, H = make(tmp_path, False)
    assert c.get("/api/companion/status").status_code == 401
    s = c.get("/api/companion/status", headers=H).json()
    assert s["device"] == "iPhone" and s["voice"] == {"stt": "whisper", "tts": "apple"} and s["share_activity"] is False
    assert {x["id"] for x in s["services"]} >= {"models", "mail", "whatsapp"}
    v = c.get("/api/companion/voice/status", headers=H).json()
    assert v["stt"]["mac_ready"] and not v["tts"]["mac_ready"]
    wav = b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 600_000                      # bigger than the normal body limit
    assert c.post("/api/companion/voice/transcribe", headers=H, content=wav).json()["text"] == "hello mac"
    assert c.post("/api/companion/voice/transcribe", headers=H, content=b"nope").status_code == 415
    assert c.post("/api/companion/voice/speak", headers=H, json={"text": "hi"}).status_code == 409
    assert c.post("/api/companion/models", headers=H, content=b"x" * 600_000).status_code == 413      # only audio and chat (photos) may be large
    assert c.post("/api/companion/chat", headers=H, content=b"x" * 13_000_000).status_code == 413


def test_agents_and_activity_need_the_share_toggle(tmp_path):
    ws, c, H = make(tmp_path, False)
    assert c.get("/api/companion/agents", headers=H).json() == {"agents": [], "shared": False}
    assert c.get("/api/companion/activity", headers=H).json()["shared"] is False
    body = {"model": "ollama|llama3", "messages": [{"role": "user", "content": "hi"}], "agent": "ag1"}
    assert c.post("/api/companion/chat", headers=H, json=body).status_code == 404

    ws, c, H = make(tmp_path, True)
    a = c.get("/api/companion/agents", headers=H).json()["agents"]
    assert a[0]["name"] == "Writer" and "system_prompt" not in a[0]
    r = c.post("/api/companion/chat", headers=H, json=body)
    evs = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    assert evs[-1] == {"done": True}
    assert ws.prov.seen[0].role == "system" and ws.prov.seen[0].content == "You write well."
    act = c.get("/api/companion/activity", headers=H).json()
    assert act["shared"] is True and act["tasks"] == [] and act["crews"] == []
