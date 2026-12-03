# SPDX-License-Identifier: AGPL-3.0-only
"""Notes and checklists (ported from Odysseus): tasks in markdown, stale-write protection, versions, reminders."""
from datetime import datetime
import pytest
from jarvis_bridge.workspace.notes.store import NoteStore, NoteError, RoutineReminders, next_due


class FakeRoutines:
    def __init__(self): self.made, self.gone = [], []
    def add(self, **kw): self.made.append(kw); return f"rt{len(self.made)}"
    def remove(self, rid): self.gone.append(rid)


def test_checklist_lifecycle(tmp_path):
    s = NoteStore(tmp_path / "n.json")
    n = s.create(title="Groceries", items=[{"text": "milk"}, {"text": "eggs", "done": True}])
    assert [i["text"] for i in n["items"]] == ["milk", "eggs"] and "- [ ] milk" in n["content"]
    out = s.toggle(n["id"], 0, text="milk", done=True)
    assert out["item"]["done"] and out["note"]["items"][0]["done"]
    with pytest.raises(NoteError) as e: s.toggle(n["id"], 0, text="bread")
    assert e.value.status == 409
    s.append(n["id"], "bread")
    assert [t["text"] for t in s.open_tasks()] == ["bread"]
    assert NoteStore(tmp_path / "n.json").get(n["id"])["title"] == "Groceries"          # persisted


def test_stale_body_write_is_refused_but_metadata_is_not(tmp_path):
    s = NoteStore(tmp_path / "n.json")
    n = s.create(title="Plan", content="v1")
    with pytest.raises(NoteError) as e: s.update(n["id"], {"content": "v2"}, base_updated_at="1999-01-01T00:00:00")
    assert e.value.status == 409 and e.value.note["content"] == "v1"
    s.update(n["id"], {"pinned": True})
    n2 = s.update(n["id"], {"content": "v2"}, base_updated_at=s.get(n["id"])["updated_at"])
    assert n2["content"] == "v2" and n2["pinned"] and n2["version_count"] == 1
    v = s.versions(n["id"])[0]
    assert s.restore(n["id"], v["id"])["content"] == "v1"


def test_due_dates_become_reminders(tmp_path):
    r = FakeRoutines(); s = NoteStore(tmp_path / "n.json", reminders=r)
    n = s.create(title="Dentist", content="Call to confirm", due_date="2030-03-04T09:30", repeat="weekly")
    assert r.made[-1]["due"] == "2030-03-04T09:30" and r.made[-1]["repeat"] == "weekly"
    s.update(n["id"], {"archived": True})
    assert r.gone == ["rt1"]
    with pytest.raises(NoteError): s.create(title="x", due_date="tomorrow")


def test_repeat_rolls_forward():
    now = datetime(2026, 11, 27, 12, 0)
    assert next_due("2026-01-31T08:00", "monthly", now) == "2026-11-30T08:00"
    assert next_due("2024-02-29", "yearly", now) == "2027-02-28"
    assert next_due("2030-01-01", "none", now) == "2030-01-01"


def test_routine_reminders_use_the_shared_scheduler():
    pytest.importorskip("jarvis_bridge.routines.store")
    from jarvis_bridge.routines.store import RoutineStore
    st = RoutineStore(":memory:")
    rr = RoutineReminders(lambda: st, lambda rt: rt)
    rid = rr.add(title="Dentist", message="Call", due="2030-03-04T09:30", repeat="weekly")
    rt = st.get(rid)
    assert rt.kind == "reminder" and rt.schedule.type == "weekly" and rt.schedule.days == [0] and rt.schedule.at == "09:30"
    rid2 = rr.add(title="Once", message="x", due="2030-03-05", repeat="none")
    assert st.get(rid2).schedule.type == "once" and st.get(rid2).schedule.at == "09:00"
    rr.remove(rid); assert st.get(rid) is None


# ---- round 24: repeating due dates ----
def test_next_due_monthly_and_yearly_terminate_for_every_day_of_month():
    from datetime import datetime
    from jarvis_bridge.workspace.notes.store import next_due
    now = datetime(2026, 12, 1, 12, 0)
    assert next_due("2026-11-15", "monthly", now) == "2026-12-15"
    assert next_due("2026-01-01", "monthly", now) == "2027-01-01"
    assert next_due("2025-06-10", "yearly", now) == "2027-06-10"
    assert next_due("2026-01-31", "monthly", datetime(2026, 2, 1)) == "2026-02-28"
    assert next_due("2026-01-31", "monthly", datetime(2026, 3, 1)) == "2026-03-31"   # keeps the anchor day
    assert next_due("2024-02-29", "yearly", datetime(2024, 3, 1)) == "2025-02-28"
    assert next_due("2026-11-15T09:30", "monthly", now) == "2026-12-15T09:30"


def test_rearm_repeating_saves_once_without_a_reminder_store(tmp_path):
    import json
    from jarvis_bridge.workspace.notes.store import NoteStore
    p = tmp_path / "notes.json"
    p.write_text(json.dumps({"notes": [{"id": "a", "title": "Rent", "content": "", "due_date": "2020-03-05", "repeat": "monthly"},
                                       {"id": "b", "title": "Old", "content": "", "due_date": "2020-03-05", "repeat": "monthly", "archived": True}]}))
    s = NoteStore(p)
    s.rearm_repeating()
    first = p.stat().st_mtime_ns
    assert json.loads(p.read_text())["notes"][0]["due_date"] > "2026-01-01"
    s.rearm_repeating()
    assert p.stat().st_mtime_ns == first          # nothing changed, nothing rewritten
