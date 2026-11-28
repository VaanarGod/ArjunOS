# SPDX-License-Identifier: AGPL-3.0-only
"""Calendar (ported from Odysseus manage_calendar): natural language to a local-time event for Calendar.app."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jarvis_bridge.inference.base import ChatChunk
from jarvis_bridge.workspace.calendar.parse import to_event, _explicit_calendar_time, _normalize_local_event_times
from jarvis_bridge.workspace.calendar import routes as croutes


def test_odysseus_time_rules():
    assert _normalize_local_event_times({"local_start": {"date": "2026-12-04", "time": "13:00"}})["dtstart"] == "2026-12-04T13:00"
    with pytest.raises(ValueError): _normalize_local_event_times({"local_start": {"date": "4 Dec", "time": "13:00"}})
    with pytest.raises(ValueError): _explicit_calendar_time("2026-03-08T02:30", "America/New_York")      # DST gap


def test_to_event_defaults_and_zones():
    e = to_event({"summary": "Lunch with Asha", "local_start": {"date": "2026-12-04", "time": "13:00"}, "location": "Cafe"}, "Asia/Kolkata")
    assert e["start"] == "2026-12-04T13:00" and e["end"] == "2026-12-04T14:00" and not e["all_day"] and e["location"] == "Cafe"
    e = to_event({"summary": "Call", "local_start": {"date": "2026-12-04", "time": "09:00"}, "timezone": "UTC"}, "Asia/Kolkata")
    assert e["start"] == "2026-12-04T14:30" and e["stated_timezone"] == "UTC"
    e = to_event({"summary": "Trip", "all_day": True, "local_start": {"date": "2026-12-24", "time": "09:00"}, "rrule": "RRULE:FREQ=YEARLY"}, "UTC")
    assert e["start"] == "2026-12-24" and e["end"] == "2026-12-25" and e["rrule"] == "FREQ=YEARLY"
    assert to_event({"missing": "What time?"}, "UTC") == {"missing": "What time?"}
    assert "missing" in to_event({"summary": "x"}, "UTC")
    with pytest.raises(ValueError):
        to_event({"summary": "x", "local_start": {"date": "2026-12-04", "time": "10:00"}, "local_end": {"date": "2026-12-04", "time": "09:00"}}, "UTC")


def test_parse_route(tmp_path):
    class Prov:
        async def chat_stream(self, model, msgs, **o):
            self.msgs = msgs
            yield ChatChunk(delta='```json\n{"summary":"Dentist","local_start":{"date":"2026-12-01","time":"10:30"},"reminder_minutes":30}\n```')
            yield ChatChunk(done=True)
    prov = Prov()
    class Svc:
        def provider_for(self, k): return prov
    class Cloud: share_personal_context = False
    class WS: svc = Svc(); cloud = Cloud()
    app = FastAPI(); app.include_router(croutes.router(WS())); c = TestClient(app)
    r = c.post("/v1/calendar/parse", json={"text": "dentist tuesday 10:30, remind me 30 min before", "model": "ollama|m", "timezone": "Asia/Kolkata", "now": "Friday 2026-11-27 20:00"}).json()
    assert r["start"] == "2026-12-01T10:30" and r["reminder_minutes"] == 30
    assert "2026-11-27" in prov.msgs[0].content
    assert c.post("/v1/calendar/parse", json={"text": "x y", "model": "cloud:openai|gpt"}).status_code == 409
