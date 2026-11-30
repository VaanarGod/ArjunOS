"""YouTube transcripts as chat context: link parsing, caption formats, fetch flow (mocked YouTube), consent, excerpting."""
import json
import httpx, pytest
from jarvis_bridge.chat import youtube as Y
from jarvis_bridge.chat.attachments import build_attachment_context, select_excerpts
from jarvis_bridge.inference.base import ChatMessage

VID = "dQw4w9WgXcQ"
import ipaddress
PUBLIC = lambda host: [ipaddress.ip_address("142.250.1.1")]


@pytest.mark.parametrize("link", [
    f"https://www.youtube.com/watch?v={VID}", f"https://youtube.com/watch?v={VID}&t=42s", f"youtu.be/{VID}",
    f"https://youtu.be/{VID}?si=abc", f"https://m.youtube.com/watch?feature=share&v={VID}", f"https://www.youtube.com/shorts/{VID}",
    f"https://www.youtube.com/embed/{VID}", f"https://www.youtube.com/live/{VID}?feature=x", f"  https://music.youtube.com/watch?v={VID}  "])
def test_video_id_reads_every_common_link_shape(link):
    assert Y.video_id(link) == VID


@pytest.mark.parametrize("link", ["", "hello", f"https://evil.com/watch?v={VID}", "https://www.youtube.com/watch?v=short",
                                  f"https://youtube.com.evil.com/watch?v={VID}", f"ftp://youtube.com/watch?v={VID}",
                                  f"https://www.youtube.com/watch?v={VID} and more", "https://www.youtube.com/@channel"])
def test_video_id_refuses_other_text(link):
    assert Y.video_id(link) is None


def test_parse_captions_handles_classic_srv3_and_json3():
    classic = '<?xml version="1.0"?><transcript><text start="0.5" dur="2">Hello &amp;amp; welcome</text><text start="3.1" dur="2">to the <b>show</b></text></transcript>'
    assert Y.parse_captions(classic) == [(0.5, "Hello & welcome"), (3.1, "to the show")]
    srv3 = '<timedtext><body><p t="1200" d="900"><s>first</s><s> part</s></p><p t="4000" d="1">second</p></body></timedtext>'
    assert Y.parse_captions(srv3) == [(1.2, "first part"), (4.0, "second")]
    j3 = json.dumps({"events": [{"tStartMs": 0, "segs": [{"utf8": "one "}, {"utf8": "two"}]}, {"tStartMs": 5000}, {"tStartMs": 9000, "segs": [{"utf8": "\n"}]}]})
    assert Y.parse_captions(j3) == [(0.0, "one two")]


def test_pick_track_prefers_language_then_human_captions():
    tracks = [{"languageCode": "de", "baseUrl": "d"}, {"languageCode": "en", "kind": "asr", "baseUrl": "a"}, {"languageCode": "en-GB", "baseUrl": "h"}]
    assert Y.pick_track(tracks)["baseUrl"] == "h"
    assert Y.pick_track(tracks, "de")["baseUrl"] == "d"
    assert Y.pick_track([{"languageCode": "fr", "baseUrl": "f"}])["baseUrl"] == "f"
    assert Y.pick_track([]) is None


def test_format_groups_into_timestamped_paragraphs():
    t = Y.Transcript(VID, "Talk", channel="Chan", duration_s=3725, auto_generated=True, language="English",
                     segments=[(i * 5.0, f"sentence {i}.") for i in range(40)])
    out = t.text()
    assert out.startswith("YouTube video: Talk\nChannel: Chan\nLength: 1:02:05\nTranscript (automatic captions")
    assert "[0:00] sentence 0." in out and "[0:35]" in out
    assert out.count("\n\n[") >= 4


def yt_transport(*, tracks=True, caption_host="www.youtube.com", status=200, seen=None):
    def handler(req: httpx.Request):
        if seen is not None: seen.append((req.method, str(req.url), dict(req.headers)))
        if req.url.path == "/watch":
            return httpx.Response(status, text='<script>var ytcfg={"INNERTUBE_API_KEY": "KEY123"};</script>')
        if req.url.path == "/youtubei/v1/player":
            body = json.loads(req.content)
            assert body["videoId"] == VID
            player = {"videoDetails": {"title": "Rust &amp; Swift", "author": "Dev Channel", "lengthSeconds": "95"}, "playabilityStatus": {"status": "OK"}}
            if tracks:
                player["captions"] = {"playerCaptionsTracklistRenderer": {"captionTracks": [
                    {"languageCode": "en", "kind": "asr", "name": {"simpleText": "English (auto-generated)"}, "baseUrl": f"https://{caption_host}/api/timedtext?v={VID}&lang=en&fmt=srv3"}]}}
            return httpx.Response(200, json=player)
        if req.url.path == "/api/timedtext":
            assert "fmt=" not in str(req.url)
            return httpx.Response(200, text='<transcript><text start="0" dur="1">hi there.</text><text start="40" dur="1">the end.</text></transcript>')
        return httpx.Response(404)
    return httpx.MockTransport(handler)


async def test_fetch_transcript_end_to_end_with_mocked_youtube():
    seen: list = []
    t = await Y.fetch_transcript(f"https://youtu.be/{VID}", transport=yt_transport(seen=seen), resolver=PUBLIC)
    assert (t.title, t.channel, t.duration_s, t.auto_generated) == ("Rust & Swift", "Dev Channel", 95, True)
    assert t.segments == [(0.0, "hi there."), (40.0, "the end.")]
    d = t.as_dict(); assert d["url"].endswith(VID) and "[0:00] hi there." in d["text"] and d["chars"] == len(d["text"])
    assert {u.split("?")[0] for _, u, _ in seen} == {"https://www.youtube.com/watch", "https://www.youtube.com/youtubei/v1/player", "https://www.youtube.com/api/timedtext"}
    assert all("cookie" not in h and "authorization" not in h for *_, h in seen)


async def test_fetch_transcript_explains_failures_plainly():
    with pytest.raises(Y.TranscriptError, match="no captions"):
        await Y.fetch_transcript(VID and f"youtu.be/{VID}", transport=yt_transport(tracks=False), resolver=PUBLIC)
    with pytest.raises(Y.TranscriptError, match="another site"):
        await Y.fetch_transcript(f"youtu.be/{VID}", transport=yt_transport(caption_host="evil.example"), resolver=PUBLIC)
    with pytest.raises(Y.TranscriptError, match="limiting"):
        await Y.fetch_transcript(f"youtu.be/{VID}", transport=yt_transport(status=429), resolver=PUBLIC)
    with pytest.raises(Y.TranscriptError, match="Offline"):
        await Y.fetch_transcript(f"youtu.be/{VID}", offline=True)
    with pytest.raises(Y.TranscriptError, match="doesn't look like"):
        await Y.fetch_transcript("https://example.com/video")
    with pytest.raises(Y.TranscriptError, match="public internet"):
        await Y.fetch_transcript(f"youtu.be/{VID}", transport=yt_transport(), resolver=lambda h: [ipaddress.ip_address("127.0.0.1")])


def long_transcript(minutes=90):
    t = Y.Transcript(VID, "Long lecture", segments=[(s * 6.0, f"At minute {s // 10} we discuss topic{s // 50} in some detail here.") for s in range(minutes * 10)])
    t.segments[700] = (4200.0, "The secret ingredient is cardamom.")
    return t.text()


def test_long_transcript_overview_question_spreads_across_the_whole_video():
    text = long_transcript()
    body, excerpted = select_excerpts(text, 6000, "summarize this video", spread=True)
    assert excerpted and len(body) <= 6000 + 400
    assert "[0:00]" in body and "topic0" in body and ("topic16" in body or "topic17" in body)  # opening and the end both present
    stamps = [l for l in body.splitlines() if l.startswith("[")]
    assert len(stamps) >= 8


def test_long_transcript_specific_question_finds_the_passage_and_keeps_coverage():
    text = long_transcript()
    body, _ = select_excerpts(text, 6000, "what is the secret ingredient?", spread=True)
    assert "cardamom" in body and "topic0" in body and ("topic16" in body or "topic17" in body)


def test_attachment_context_labels_youtube_transcripts():
    msgs = [ChatMessage("user", "summarize", attachments=({"name": "Long lecture", "kind": "youtube", "text": long_transcript()},)),
            ChatMessage("assistant", "ok"), ChatMessage("user", "and the ingredient?")]
    ctx = build_attachment_context(msgs, "what is the secret ingredient", 8000)
    assert len(ctx.blocks) == 1 and 'YouTube video transcript "Long lecture"' in ctx.blocks[0] and "cardamom" in ctx.blocks[0]
    assert ctx.uses[0].excerpted and ctx.uses[0].used_chars <= 8400


async def test_http_route_needs_one_time_consent_then_remembers(tmp_path, monkeypatch):
    from jarvis_bridge.api import server
    async def fake(url, **kw):
        assert kw["offline"] is False
        return Y.Transcript(VID, "Mock video", segments=[(0.0, "hello.")])
    monkeypatch.setattr(server, "fetch_transcript", fake)
    app = server.create_app(tmp_path / "st", "t" * 40)
    h = {"Authorization": "Bearer " + "t" * 40, "Host": "127.0.0.1:1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:1", headers=h) as c:
        r = await c.post("/v1/youtube/transcript", json={"url": f"youtu.be/{VID}"}); assert r.status_code == 409
        r = await c.post("/v1/youtube/transcript", json={"url": f"youtu.be/{VID}", "consent": True}); assert r.status_code == 200
        assert r.json()["title"] == "Mock video" and "[0:00] hello." in r.json()["text"]
        assert (await c.get("/v1/settings")).json()["youtube_consented"] is True
        r = await c.post("/v1/youtube/transcript", json={"url": f"youtu.be/{VID}"}); assert r.status_code == 200
        r = await c.put("/v1/settings", json={"youtube_consented": False}); assert r.status_code == 200
        r = await c.post("/v1/youtube/transcript", json={"url": f"youtu.be/{VID}"}); assert r.status_code == 409


async def test_http_route_reports_transcript_errors_as_422(tmp_path, monkeypatch):
    from jarvis_bridge.api import server
    async def fake(url, **kw): raise Y.TranscriptError("This video has no captions or transcript, so there's nothing to read.")
    monkeypatch.setattr(server, "fetch_transcript", fake)
    app = server.create_app(tmp_path / "st", "t" * 40)
    h = {"Authorization": "Bearer " + "t" * 40, "Host": "127.0.0.1:1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:1", headers=h) as c:
        r = await c.post("/v1/youtube/transcript", json={"url": f"youtu.be/{VID}", "consent": True})
        assert r.status_code == 422 and "no captions" in r.json()["detail"]
