"""Work → Meetings: recording folders, local transcription of both tracks, local-model notes, failures that keep the meeting."""
import asyncio, json, math, wave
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
        name = args[args.index("-f") + 1].rsplit("/", 1)[-1]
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
                       "others.wav": ["[00:00:02.500 --> 00:00:04.000] Ship it Friday."]})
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
