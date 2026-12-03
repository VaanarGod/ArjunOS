# SPDX-License-Identifier: Apache-2.0
"""Phone ↔ Mac chat history sync, shared appearance, and photos for models that can't see them."""
import base64, json
from fastapi.testclient import TestClient
from jarvis_bridge.workspace.companion.pairing import TokenStore
from jarvis_bridge.workspace.companion.server import create_companion_app
from jarvis_bridge.workspace.companion.service import Companion
from test_workspace_companion import FakeWS

CID = "0F8E2C1A-1111-4222-8333-944455556666"


def chat(updated, text="hi", cid=CID):
    return {"id": cid, "title": "T", "createdAt": "2026-12-01T10:00:00Z", "updatedAt": updated, "temporary": False,
            "messages": [{"id": "A0000000-0000-4000-8000-000000000000", "role": "user", "content": text, "createdAt": "2026-12-01T10:00:00Z"}]}


def make(tmp_path):
    ws = FakeWS()
    state = tmp_path / "state"; state.mkdir()
    ws.companion = Companion(ws, state, server_factory=None, addresses=lambda: ["192.168.1.2"])
    store = TokenStore(tmp_path / "t.json"); _, raw = store.mint("iPhone")
    return ws, TestClient(create_companion_app(ws, store), base_url="http://192.168.1.2:8766"), {"Authorization": "Bearer " + raw}, tmp_path / "conversations"


def test_chats_sync_both_ways_newest_wins(tmp_path):
    ws, c, H, conv = make(tmp_path)
    assert c.get("/api/companion/chats").status_code == 401
    assert c.get("/api/companion/chats", headers=H).json() == {"chats": []}
    # phone → Mac
    r = c.put(f"/api/companion/chats/{CID}", headers=H, content=json.dumps(chat("2026-12-02T10:00:00Z")))
    assert r.status_code == 200 and (conv / f"{CID}.json").exists()
    assert c.get("/api/companion/chats", headers=H).json()["chats"][0]["updatedAt"] == "2026-12-02T10:00:00Z"
    # the Mac edits it later (the app rewrites the file) → the phone gets the Mac's copy and can't overwrite it with an older one
    (conv / f"{CID}.json").write_text(json.dumps(chat("2026-12-02T11:00:00Z", "from mac")))
    assert c.get(f"/api/companion/chats/{CID}", headers=H).json()["messages"][0]["content"] == "from mac"
    r = c.put(f"/api/companion/chats/{CID}", headers=H, content=json.dumps(chat("2026-12-02T10:30:00Z", "stale")))
    assert r.status_code == 409 and r.json()["chat"]["updatedAt"] == "2026-12-02T11:00:00Z"
    # bad data is refused
    assert c.put(f"/api/companion/chats/{CID}", headers=H, content=json.dumps(chat("2026-12-02T12:00:00Z", cid="0F8E2C1A-1111-4222-8333-000000000000"))).status_code == 400
    assert c.put("/api/companion/chats/../../x", headers=H, content=b"{}").status_code in (400, 404)
    assert c.put(f"/api/companion/chats/{CID}", headers=H, content=b"nope").status_code == 400
    # a chat with photos may be bigger than the normal request limit
    big = chat("2026-12-02T12:00:00Z", "x" * 700_000)
    assert c.put(f"/api/companion/chats/{CID}", headers=H, content=json.dumps(big)).status_code == 200
    # deleting on the phone moves the Mac's file to the trash (recoverable)
    assert c.delete(f"/api/companion/chats/{CID}", headers=H).json() == {"removed": True}
    assert not (conv / f"{CID}.json").exists() and list((tmp_path / "state" / "companion_trash").glob(f"{CID}-*.json"))
    assert c.get(f"/api/companion/chats/{CID}", headers=H).status_code == 404


def test_appearance_shared_newest_wins(tmp_path):
    ws, c, H, _ = make(tmp_path)
    assert c.get("/api/companion/appearance", headers=H).json() == {"appearance": None}
    assert ws.companion.set_appearance({"design": "dark", "tint": "plum", "updated": 100})["tint"] == "plum"
    a = c.get("/api/companion/appearance", headers=H).json()["appearance"]
    assert a["design"] == "dark" and a["tint"] == "plum"
    assert c.put("/api/companion/appearance", headers=H, json={"design": "dark", "tint": "pink", "updated": 200}).status_code == 422
    assert c.put("/api/companion/appearance", headers=H, json={"design": "dark", "tint": "forest", "updated": 50}).json()["appearance"]["tint"] == "plum"
    assert c.put("/api/companion/appearance", headers=H, json={"design": "classic", "tint": "midnight", "updated": 300}).json()["appearance"]["source"] == "phone"
    assert Companion(ws, tmp_path / "state").appearance["tint"] == "midnight"          # kept across restarts


def test_photo_for_a_model_that_cannot_see_goes_as_text(tmp_path):
    ws, c, H, _ = make(tmp_path)
    class Caps: vision = False
    class M: id = "llama3"; local = True; capabilities = Caps()
    async def lm(): return [M()]
    ws.prov.list_models = lm
    jpg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 40).decode()
    body = {"model": "ollama|llama3", "messages": [{"role": "user", "content": "what does it say?", "images": [jpg], "image_text": "EXIT 12"}]}
    assert c.post("/api/companion/chat", headers=H, json=body).status_code == 200
    m = ws.prov.seen[-1]
    assert m.images_b64 == () and "EXIT 12" in m.content and m.content.startswith("what does it say?")
    body["messages"][0].pop("image_text")
    c.post("/api/companion/chat", headers=H, json=body)
    assert "cannot see" in ws.prov.seen[-1].content
    Caps.vision = True
    c.post("/api/companion/chat", headers=H, json=body)
    assert ws.prov.seen[-1].images_b64 == (jpg,)


def test_ping_lists_wifi_before_tailscale(tmp_path, monkeypatch):
    from jarvis_bridge.workspace.companion import server
    ws, c, H, _ = make(tmp_path)
    ws.companion._addresses = lambda: ["100.101.1.2", "192.168.1.2"]
    monkeypatch.setattr(server, "_local_host_name", lambda: "tanish-mac.local")
    server._ADDR_CACHE.update(at=0.0, list=[])
    assert c.get("/api/companion/ping", headers=H).json()["addresses"] == ["192.168.1.2", "tanish-mac.local", "100.101.1.2"]
