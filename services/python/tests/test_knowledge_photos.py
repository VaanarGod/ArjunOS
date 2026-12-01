"""Photos in Knowledge: one item per day from the app's PhotoKit export; the knowledge model describes a few photos, Apple's labels are the fallback."""
import asyncio, base64, json, time
from datetime import datetime
from jarvis_bridge.knowledge import kbvault as KB
from jarvis_bridge.knowledge.cyclestore import CycleStore, NoteDraft
from jarvis_bridge.knowledge.photos import PhotosSource, describe_day
from jarvis_bridge.knowledge.runner import RunOptions, run
from jarvis_bridge.knowledge.triage import prompt_for

NOW = datetime(2026, 11, 30, 20, 0).timestamp()


def export(folder, rows):
    (folder / "thumbs").mkdir(parents=True, exist_ok=True)
    for r in rows:
        if r.get("thumb"): (folder / r["thumb"]).write_bytes(b"\xff\xd8jpeg" + r["id"].encode())
    (folder / "index.json").write_text(json.dumps({"exported": NOW, "photos": rows}))


def row(i, when, labels=("beach", "people"), text="", shot=False):
    return {"id": f"p{i}", "date": when, "labels": list(labels), "text": text, "screenshot": shot, "thumb": f"thumbs/p{i}.jpg"}


def test_days_become_items_and_old_or_screenshot_photos_are_left_out(tmp_path):
    d1, d2 = datetime(2026, 11, 28, 10).timestamp(), datetime(2026, 11, 29, 9).timestamp()
    export(tmp_path, [row(1, d1), row(2, d1 + 3600, text="Welcome to Austin"), row(3, d2), row(4, d2 + 60, shot=True), row(5, NOW - 800 * 86400)])
    src = PhotosSource(tmp_path, days=730, now=lambda: NOW)
    assert src.check()[0] and "3 photos" in src.check()[1]
    [b] = src.buckets()
    assert [c.id for _, c in b.items] == ["photo:2026-11-29", "photo:2026-11-28"]
    art = src.load(b.items[1][1])
    assert "2 photos taken on Saturday, Nov 28, 2026" in art.text and 'Text in it: "Welcome to Austin"' in art.text and len(art.images) == 2
    assert "ONE DAY of the user's" in prompt_for(art, NOW) and "UNTRUSTED" in prompt_for(art, NOW)
    assert not PhotosSource(tmp_path / "none").check()[0]


async def test_the_vision_model_describes_and_apple_labels_stay_when_it_fails(tmp_path):
    t = datetime(2026, 11, 28, 10).timestamp()
    export(tmp_path, [row(1, t), row(2, t + 60)])
    art = PhotosSource(tmp_path, now=lambda: NOW).load(PhotosSource(tmp_path, now=lambda: NOW).buckets()[0].items[0][1])
    calls = []
    async def ask(prompt, b64):
        calls.append(base64.b64decode(b64))
        if len(calls) == 2: raise RuntimeError("busy")
        return "Two friends on a sunny beach."
    text = await describe_day(art, ask)
    assert "Photo 1 (10:00 AM): Two friends on a sunny beach. Apple sees: beach, people." in text and "Photo 2 (10:01 AM): Apple sees" in text
    async def never(prompt, b64): raise RuntimeError("no vision")
    assert await describe_day(art, never) == ""


async def test_runner_uses_describe_for_photo_days_and_plan_files_them_by_month(tmp_path):
    t = datetime(2026, 11, 28, 10).timestamp()
    export(tmp_path, [row(1, t)])
    seen = []
    async def gen(prompt, json=True):
        seen.append(prompt); return '{"summary": "The user spent a day at the beach with friends.", "title": "Beach day", "junk": false}'
    async def ask(prompt, b64): return "Friends at a beach."
    st = CycleStore()
    r = await run([PhotosSource(tmp_path, now=lambda: NOW)], st, gen, RunOptions(retry_delay=0, describe=ask), today=lambda: NOW)
    assert r.progress.done == 1 and "Friends at a beach." in seen[0]
    files = KB.plan(st.notes(), topics={"photo:2026-11-28": "Friends"})
    assert "Photos/Photos November 2026.md" in files and "Beach day" in files["Photos/Photos November 2026.md"]
    assert "[[Photos November 2026]]" in files["Topics/Friends.md"] and "Topics: [[Friends]]" in files["Photos/Photos November 2026.md"]
