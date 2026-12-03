"""Work → Meetings: recording folders, local transcription of both tracks, local-model notes, failures that keep the meeting."""
import asyncio, json, math, wave
from pathlib import Path
from types import SimpleNamespace
import httpx, pytest
from jarvis_bridge.meetings import transcribe as T
from jarvis_bridge.meetings.service import Meetings, MeetingError, _parts, _split_title, make_llm_for


def write_wav(path, seconds, loud_ranges=(), rate=16000):
    """Silence, with a 300 Hz tone (amplitude 3000) inside each (start, end) range."""
    frames = bytearray()
    for i in range(int(seconds * rate)):
        t = i / rate
        v = int(3000 * math.sin(2 * math.pi * 300 * t)) if any(a <= t < b for a, b in loud_ranges) else 0
        frames += v.to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(bytes(frames))


class FakeEngines:
    """whisper.cpp stand-in: prints timestamped lines for whichever file it is given."""
    def __init__(self, lines_by_name, engine="whisper"):
        self.lines, self.engine, self.calls = lines_by_name, engine, []
    def find(self):
        return SimpleNamespace(whisper_cpp="/bin/whisper-cli", ggml_model=SimpleNamespace(name="ggml-base.en.bin", __str__=lambda s: "m"))
    def stt_engine(self, f=None): return self.engine
    def _exec(self, args, f, timeout):
        name = args[args.index("-f") + 1].rsplit("/", 1)[-1].replace(".voiced", "")      # only the parts with sound are sent
        self.calls.append((name, timeout))
        return SimpleNamespace(stdout="\n".join(self.lines.get(name, [])))


def test_parse_whisper_cpp_lines():
    out = "whisper_init...\n[00:00:01.000 --> 00:00:04.500]   Hello there.\n[00:01:02.250 --> 00:01:05.000]  Next item.\n"
    assert T.parse_whisper_cpp(out) == [(1.0, 4.5, "Hello there."), (62.25, 65.0, "Next item.")]


def test_silence_and_noise_tags_are_dropped(tmp_path):
    write_wav(tmp_path / "you.wav", 6, [(0, 2)])
    eng = FakeEngines({"you.wav": ["[00:00:00.000 --> 00:00:02.000] Real words.", "[00:00:03.000 --> 00:00:05.000] Thank you.",
                                   "[00:00:00.500 --> 00:00:01.500] [BLANK_AUDIO]"]})
    segs = T.transcribe_track(eng, T.Track(tmp_path / "you.wav"), "You")
    assert [s.text for s in segs] == ["Real words."]                       # "Thank you." was said over silence


def test_a_silent_track_is_not_sent_to_whisper(tmp_path):
    write_wav(tmp_path / "you.wav", 3)
    eng = FakeEngines({})
    assert T.transcribe_track(eng, T.Track(tmp_path / "you.wav"), "You") == [] and eng.calls == []


def test_apple_only_explains_how_to_get_whisper(tmp_path):
    write_wav(tmp_path / "you.wav", 2, [(0, 2)])
    with pytest.raises(T.TranscribeError, match="Settings → Voice"):
        T.transcribe_track(FakeEngines({}, engine="apple"), T.Track(tmp_path / "you.wav"), "You")


def test_sherpa_engines_get_short_pieces(tmp_path):
    write_wav(tmp_path / "o.wav", 60, [(0, 10), (40, 50)])
    seen = []
    class Sherpa(FakeEngines):
        def find(self): return SimpleNamespace(whisper_cpp=None, ggml_model=None)
        def transcribe(self, wav, engine):
            seen.append(len(wav)); return {"text": f"piece {len(seen)}"}
    segs = T.transcribe_track(Sherpa({}, engine="parakeet"), T.Track(tmp_path / "o.wav"), "Others")
    assert len(seen) == 2 and [s.start for s in segs] == [0.0, 28.0]       # 28-56 s holds the second tone; 56-60 s is silent


def test_merge_drops_your_echo_of_the_others():
    you = [T.Segment(1.0, 3.0, "You", "We should ship on Friday."), T.Segment(5.0, 6.0, "You", "Sounds good to me.")]
    others = [T.Segment(1.2, 3.1, "Others", "we should ship on friday"), T.Segment(7.0, 8.0, "Others", "Great.")]
    m = T.merge(you, others)
    assert [(s.speaker, s.text) for s in m] == [("Others", "we should ship on friday"), ("You", "Sounds good to me."), ("Others", "Great.")]
    assert T.to_markdown(m).splitlines()[0] == "[00:01] Others: we should ship on friday"


def test_parts_and_title():
    assert len(_parts("a\n" * 10)) == 1
    long = "\n".join(f"[00:{i % 60:02d}] You: " + "word " * 40 for i in range(400))
    ps = _parts(long)
    assert 2 <= len(ps) <= 13 and all(len(p) <= max(8000, len(long) // 12) + 400 for p in ps)
    assert _split_title("<think>x</think>Title: **Budget review**\n## Summary\nOk.") == ("Budget review", "## Summary\nOk.")
    assert _split_title("## Summary\nOk.") == ("", "## Summary\nOk.")


def run_job(m, mid):
    async def go():
        m.finish(mid, "ollama|qwen")
        while m._tasks: await asyncio.sleep(0.01)
    asyncio.run(go())


def test_full_job_transcribes_deletes_audio_and_writes_notes(tmp_path):
    asked = []
    def llm_for(ref):
        async def call(messages, **kw):
            asked.append(messages); return "Title: Launch sync\n## Summary\nThey agreed to ship Friday.\n## Action items\n- [ ] You: send the notes"
        return call
    eng = FakeEngines({"you.wav": ["[00:00:00.000 --> 00:00:02.000] I'll send the notes."],
                       "others.wav": ["[00:00:01.000 --> 00:00:02.500] Ship it Friday."]})   # whisper sees only 1.5 s..5 s of this track
    m = Meetings(tmp_path, engines=lambda: eng, llm_for=llm_for, clock=lambda: 1000.0)
    meta = m.start("Zoom")
    assert meta["status"] == "recording" and meta["files"]["you"].endswith("you.wav")
    write_wav(meta["files"]["you"], 5, [(0, 2)]); write_wav(meta["files"]["others"], 5, [(2.5, 4)])
    run_job(m, meta["id"])
    got = m.get(meta["id"])
    assert got["status"] == "done" and got["title"] == "Launch sync" and got["segments"] == 2
    assert [s["speaker"] for s in got["transcript"]] == ["You", "Others"]
    assert got["summary"].startswith("## Summary")
    assert not list((tmp_path / "meetings" / meta["id"]).glob("*.wav"))          # recordings are not kept
    fenced = asked[0][1]["content"]
    assert "UNTRUSTED" in fenced and "You: I'll send the notes." in fenced
    with pytest.raises(MeetingError): m.finish(meta["id"])                       # already finished


def test_failures_keep_the_meeting_and_retry_resummarizes(tmp_path):
    calls = {"n": 0}
    def llm_for(ref):
        async def call(messages, **kw):
            calls["n"] += 1
            if calls["n"] == 1: raise RuntimeError("model is loading")
            return "Title: Second try\n## Summary\nFine."
        return call
    eng = FakeEngines({"others.wav": ["[00:00:00.000 --> 00:00:02.000] Hello."]})
    m = Meetings(tmp_path, engines=eng, llm_for=llm_for)
    meta = m.start("Teams")
    write_wav(meta["files"]["others"], 3, [(0, 2)])
    run_job(m, meta["id"])
    assert m.get(meta["id"])["status"] == "failed" and "model is loading" in m.get(meta["id"])["error"]
    async def retry():
        m.finish(meta["id"], retry=True)
        while m._tasks: await asyncio.sleep(0.01)
    asyncio.run(retry())
    got = m.get(meta["id"])
    assert got["status"] == "done" and got["title"] == "Second try" and len(eng.calls) == 1    # Whisper ran once; the transcript was reused


def test_nothing_recorded_and_no_model(tmp_path):
    m = Meetings(tmp_path, engines=FakeEngines({}), llm_for=lambda r: None)
    a = m.start("Zoom"); run_job(m, a["id"])
    assert "Nothing was recorded" in m.get(a["id"])["error"]
    b = m.start("Zoom"); write_wav(b["files"]["others"], 2, [(0, 2)])
    m.engines = FakeEngines({"others.wav": ["[00:00:00.000 --> 00:00:02.000] Hi."]})
    async def go():
        m.finish(b["id"], "")
        while m._tasks: await asyncio.sleep(0.01)
    asyncio.run(go())
    assert m.get(b["id"])["status"] == "failed" and "local model" in m.get(b["id"])["error"]


def test_interrupted_jobs_show_as_failed_and_ids_are_checked(tmp_path):
    m = Meetings(tmp_path)
    a = m.start("Zoom"); m._update(a["id"], status="transcribing")
    assert Meetings(tmp_path).list()[0]["status"] == "failed"
    for bad in ("../x", "ABC", ""):
        with pytest.raises(MeetingError): m.get(bad)
    m.rename(a["id"], "Weekly"); assert m.get(a["id"])["title"] == "Weekly"
    m.delete(a["id"]); assert m.list() == []


def test_hosted_models_are_refused():
    svc = SimpleNamespace(provider_for=lambda k: SimpleNamespace(local=False))
    llm_for = make_llm_for(svc)
    for ref in ("cloud:openai|gpt", "cli:claude|x", "remote|m", ""):
        with pytest.raises(MeetingError, match="local model|on this Mac"): llm_for(ref)


async def test_http_routes(tmp_path):
    from jarvis_bridge.api import server
    app = server.create_app(tmp_path / "st", "t" * 40, offline=True)
    h = {"Authorization": "Bearer " + "t" * 40, "Host": "127.0.0.1:1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:1", headers=h) as c:
        r = await c.post("/v1/meetings", json={"app": "Zoom"}); assert r.status_code == 201
        mid = r.json()["id"]; assert r.json()["audio_dir"].endswith(mid)
        assert [x["id"] for x in (await c.get("/v1/meetings")).json()["meetings"]] == [mid]
        assert (await c.patch(f"/v1/meetings/{mid}", json={"title": "Standup"})).json()["title"] == "Standup"
        assert (await c.post(f"/v1/meetings/{mid}/finish", json={"model": "cloud:x"})).status_code == 422   # not endpoint|model
        assert (await c.get("/v1/meetings/zzz")).status_code == 404
        assert (await c.delete(f"/v1/meetings/{mid}")).json() == {"ok": True}


# ---------------------------------------------------------------- follow-ups: action items → draft to-dos (saved to Reminders by the app)
from datetime import date
from jarvis_bridge.meetings.followups import action_items, parse_due

NOTES = """## Summary
We agreed to ship.

## Action items
- [ ] You: send the deck to Priya, by Friday
- [ ] Others (Sam): fix the login bug by 2026-12-10
- [ ] **You**: book the room (tomorrow)
- [ ] update the changelog
- [ ] None

## Open questions
- [ ] Not an action item
"""


def test_action_items_become_drafts():
    mon = datetime_ts(2026, 11, 30)                     # a Monday
    items = action_items(NOTES, mon)
    assert [i["title"] for i in items] == ["send the deck to Priya", "fix the login bug", "book the room", "update the changelog"]
    assert [i["due"] for i in items] == ["2026-12-04", "2026-12-10", "2026-12-01", None]
    assert [i["mine"] for i in items] == [True, False, True, True]
    assert items[1]["owner"] == "Others (Sam)" and items[0]["due_text"] == "Friday"
    assert action_items("## Summary\nNo actions.", mon) == []


def test_due_phrases():
    mon = date(2026, 11, 30)
    assert parse_due("next Friday", mon) == date(2026, 12, 11)
    assert parse_due("end of the week", mon) == date(2026, 12, 4)
    assert parse_due("next week", mon) == date(2026, 12, 7)
    assert parse_due("Dec 5", mon) == date(2026, 12, 5) and parse_due("5th of January", mon) == date(2027, 1, 5)
    assert parse_due("end of month", mon) == date(2026, 11, 30)
    assert parse_due("when we can", mon) is None and parse_due("Feb 30", mon) is None
    assert action_items("## Action items\n- You: call Bob by when possible", 0)[0]["title"] == "call Bob by when possible"


def datetime_ts(y, m, d):
    from datetime import datetime
    return datetime(y, m, d, 10).timestamp()


async def test_http_followups(tmp_path):
    from jarvis_bridge.api import server
    app = server.create_app(tmp_path / "st", "t" * 40, offline=True)
    h = {"Authorization": "Bearer " + "t" * 40, "Host": "127.0.0.1:1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:1", headers=h) as c:
        mid = (await c.post("/v1/meetings", json={"app": "Zoom"})).json()["id"]
        assert (await c.get(f"/v1/meetings/{mid}/followups")).json()["items"] == []
        (tmp_path / "st" / "meetings" / mid / "summary.md").write_text(NOTES)
        got = (await c.get(f"/v1/meetings/{mid}/followups")).json()
        assert len(got["items"]) == 4 and not any(i["saved"] for i in got["items"])
        r = await c.post(f"/v1/meetings/{mid}/followups/saved", json={"items": [{"id": "a1", "title": "Send deck", "due": "2026-12-04"}, {"id": "a9"}]})
        assert [i["saved"] for i in r.json()["items"]] == [True, False, False, False] and r.json()["saved_count"] == 1
        assert (await c.post(f"/v1/meetings/{mid}/followups/saved", json={"items": [{"id": "x; rm"}]})).status_code == 422
        assert (await c.get("/v1/meetings/zzz/followups")).status_code == 404


# ---------------------------------------------------------------- long meetings: whole call, however long
def write_long_wav(path, seconds, voiced, rate=16000):
    """Fast: quiet hiss for `seconds`, with a 300 Hz tone for each (start, end) in `voiced`."""
    import array
    hiss = array.array("h", [(-30, 30)[i % 2] for i in range(rate)])
    a = array.array("h", hiss * int(seconds))
    tone = array.array("h", [int(3000 * math.sin(2 * math.pi * 300 * i / rate)) for i in range(rate)])
    for s, e in voiced:
        for sec in range(int(s), int(e)): a[sec * rate:(sec + 1) * rate] = tone
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(a.tobytes())


class JoinedFileWhisper(FakeEngines):
    """Answers like whisper.cpp would for the joined file: one line per stretch with sound, in the joined file's own clock."""
    def _exec(self, args, f, timeout):
        p = args[args.index("-f") + 1]; self.calls.append((p.rsplit("/", 1)[-1], timeout))
        tr = T.Track(Path(p)); lines, t, start = [], 0.0, None
        while t < tr.seconds:
            loud = tr.rms(t, t + 0.5) >= T.QUIET_RMS
            if loud and start is None: start = t
            if not loud and start is not None:
                lines.append(f"[00:{int(start // 60):02d}:{start % 60:06.3f} --> 00:{int(t // 60):02d}:{t % 60:06.3f}] Line {len(lines) + 1}."); start = None
            t += 0.5
        return SimpleNamespace(stdout="\n".join(lines))


def test_a_70_minute_call_is_transcribed_to_the_end(tmp_path):
    p = tmp_path / "you.wav"
    write_long_wav(p, 70 * 60, [(30, 33), (10 * 60, 10 * 60 + 4), (35 * 60, 35 * 60 + 3), (68 * 60, 68 * 60 + 3), (69 * 60 + 50, 69 * 60 + 53)])
    track = T.Track(p)
    assert track.has_sound() and round(track.seconds) == 4200
    eng = JoinedFileWhisper({})
    segs = T.transcribe_track(eng, track, "You")
    assert [round(s.start) for s in segs] == [30, 600, 2100, 4080, 4190]           # every stretch, in the call's own clock
    assert all(s.end - s.start < 6 for s in segs)
    assert eng.calls[0][0] == "you.voiced.wav" and not (tmp_path / "you.voiced.wav").exists()
    assert eng.calls[0][1] == 600                                                   # only ~25 s of sound is sent, not 70 minutes
    md = T.to_markdown(segs)
    assert md.count("You:") == 5 and "[69:50] You: Line 5." in md                    # lines far apart are not glued together


def test_a_long_quiet_stretch_does_not_hide_rare_speech(tmp_path):
    p = tmp_path / "others.wav"
    write_long_wav(p, 90 * 60, [(45 * 60, 45 * 60 + 2)])                            # 2 s of speech in a 90-minute track
    assert T.Track(p).has_sound() and T.voiced_regions(T.Track(p)) == [(2699.0, 2703.0)]
