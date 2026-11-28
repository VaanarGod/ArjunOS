"""Every field the Settings → Knowledge sources page sends is accepted by PUT /settings, validated, and audited as counts only."""
import json
from test_api import Env
from mockservers import free_port

PAGE_PATCH = {"knowledge_enabled": True, "knowledge_consented": True, "knowledge_path": "/tmp/kb-test", "knowledge_imessage": True,
              "knowledge_imessage_chats": ["iMessage;-;+15551234567"], "knowledge_whatsapp": True, "knowledge_whatsapp_chats": ["*"],
              "knowledge_notes": True, "knowledge_imessage_days": 180, "knowledge_folders": ["downloads", "/Users/me/Papers"],
              "knowledge_model": "127.0.0.1:11434|qwen3.5:4b", "knowledge_auto_context": False, "knowledge_context_chars": 6000,
              "knowledge_schedule": "nightly", "knowledge_schedule_hour": 2, "knowledge_schedule_interval_hours": 12,
              "knowledge_schedule_ac_only": False, "knowledge_schedule_min_free_mb": 4000, "knowledge_max_items_per_run": 300}


async def test_page_patch_round_trips_and_audit_keeps_counts_only(tmp_path):
    e = Env(tmp_path, free_port())
    async with e.client() as c:
        r = await c.put("/v1/settings", json=PAGE_PATCH); assert r.status_code == 200, r.text
        got = (await c.get("/v1/settings")).json()
        assert {k: got[k] for k in PAGE_PATCH} == PAGE_PATCH
        for bad in ({"knowledge_schedule": "hourly"}, {"knowledge_schedule_hour": 24}, {"knowledge_model": "no-bar"}, {"knowledge_imessage_days": 0}):
            assert (await c.put("/v1/settings", json=bad)).status_code == 422, bad
        audit = (await c.get("/v1/audit")).json()
        blob = json.dumps(audit); assert "settings_changed" in blob
        assert "+15551234567" not in blob and "/Users/me/Papers" not in blob           # phone numbers and folder names never reach the audit log
