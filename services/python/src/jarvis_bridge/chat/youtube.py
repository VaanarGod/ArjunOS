"""YouTube transcripts as chat context.

The user pastes a YouTube link (or uses "YouTube video…" in the composer); the app asks the bridge for the video's
captions and attaches them to the chat like a file (kind "youtube"). From then on chat/attachments.py gives the model the
parts of the transcript that fit its budget: the passages that match each question, or an even spread across the whole
video for "summarize"-type questions, so even a 2B model with a small budget sees the full arc of a long video.

Network: only www.youtube.com is contacted (the watch page, the player endpoint the YouTube web/mobile apps use, and the
caption track URL it returns, which must also be on youtube.com). Off until the user agrees once (setting
`youtube_consented`); offline mode refuses. No account, cookies or credentials are sent. The transcript is UNTRUSTED text.
"""
from __future__ import annotations
import html as _html, json, re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit
import httpx
from ..security.netguard import EndpointRejected
from ..workspace.research.fetch import check_public_url

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
MAX_BYTES = 6_000_000
MAX_CHARS = 600_000                      # about 10+ hours of speech; the app's attachment limit is 700k
PARA_SECONDS = 30                        # one timestamped paragraph per ~30 s of speech
_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be",
          "youtube-nocookie.com", "www.youtube-nocookie.com"}
_KEY = re.compile(r'"INNERTUBE_API_KEY"\s*:\s*"([A-Za-z0-9_-]+)"')
_INITIAL = re.compile(r"ytInitialPlayerResponse\s*=\s*(\{.+?\})\s*;\s*(?:var\s|</script>)", re.S)
_TAG = re.compile(r"<[^>]+>")


class TranscriptError(Exception):
    """A plain-language reason the transcript couldn't be read (shown to the user as is)."""


@dataclass
class Transcript:
    video_id: str
    title: str
    channel: str = ""
    language: str = ""
    auto_generated: bool = False
    duration_s: int = 0
    segments: list = field(default_factory=list)     # (start_seconds, text)

    def text(self) -> str:
        return format_transcript(self)

    def as_dict(self) -> dict:
        body = self.text()
        return {"video_id": self.video_id, "url": f"https://www.youtube.com/watch?v={self.video_id}", "title": self.title,
                "channel": self.channel, "language": self.language, "auto_generated": self.auto_generated,
                "length_s": self.duration_s, "chars": len(body), "text": body}


def video_id(link: str) -> str | None:
    """The 11-character video id in a YouTube link (watch, youtu.be, shorts, embed, live), else None."""
    s = (link or "").strip()
    if not s or len(s) > 2048 or any(c.isspace() for c in s): return None
    if "://" not in s: s = "https://" + s
    try: p = urlsplit(s)
    except ValueError: return None
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or host not in _HOSTS: return None
    cand = None
    if host.endswith("youtu.be"):
        cand = p.path.strip("/").split("/")[0]
    elif p.path in ("/watch", "/watch/"):
        cand = (parse_qs(p.query).get("v") or [None])[0]
    else:
        parts = [x for x in p.path.split("/") if x]
        if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v", "e"): cand = parts[1]
    return cand if cand and _ID.match(cand) else None


def _clock(sec: float) -> str:
    s = int(sec); h, m = divmod(s, 3600); m, s = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_transcript(t: Transcript) -> str:
    """Header + timestamped paragraphs ("[12:30] …"), so a model can say where in the video something is said."""
    head = [f"YouTube video: {t.title}"]
    if t.channel: head.append(f"Channel: {t.channel}")
    if t.duration_s: head.append(f"Length: {_clock(t.duration_s)}")
    head.append("Transcript" + (" (automatic captions, may contain mistakes)" if t.auto_generated else "")
                + (f", language {t.language}" if t.language else "") + ":")
    paras, cur, start = [], [], None
    for sec, txt in t.segments:
        if start is None: start = sec
        cur.append(txt)
        if sec - start >= PARA_SECONDS and re.search(r"[.!?…]$|^\S+$", txt) or sec - start >= PARA_SECONDS * 2:
            paras.append(f"[{_clock(start)}] " + " ".join(cur)); cur, start = [], None
    if cur: paras.append(f"[{_clock(start or 0)}] " + " ".join(cur))
    out = "\n".join(head) + "\n\n" + "\n\n".join(paras)
    return out[:MAX_CHARS]


def _clean(s: str) -> str:
    s = _html.unescape(_TAG.sub("", _html.unescape(s or "")))
    return re.sub(r"\s+", " ", s.replace("​", "")).strip()


def parse_captions(body: str) -> list:
    """Caption track body → [(start_seconds, text)]. Handles the classic timedtext XML, srv3 XML and json3."""
    body = (body or "").strip()
    segs: list = []
    if body.startswith("{"):
        try: data = json.loads(body)
        except ValueError: data = {}
        for ev in data.get("events") or []:
            txt = _clean("".join(sg.get("utf8", "") for sg in ev.get("segs") or []))
            if txt: segs.append((float(ev.get("tStartMs", 0)) / 1000, txt))
        return segs
    for m in re.finditer(r'<text\b([^>]*)>(.*?)</text>', body, re.S):              # classic: <text start="1.2" dur="3">
        st = re.search(r'start="([\d.]+)"', m.group(1))
        txt = _clean(m.group(2))
        if txt: segs.append((float(st.group(1)) if st else 0.0, txt))
    if segs: return segs
    for m in re.finditer(r'<p\b([^>]*)>(.*?)</p>', body, re.S):                    # srv3: <p t="1200" d="3000"><s>…</s></p>
        st = re.search(r'\bt="(\d+)"', m.group(1))
        txt = _clean(m.group(2))
        if txt: segs.append((int(st.group(1)) / 1000 if st else 0.0, txt))
    return segs


def pick_track(tracks: list, lang: str | None = None) -> dict | None:
    """Prefer the requested language, then English; within a language, human captions over automatic ones."""
    if not tracks: return None
    want = [x.lower() for x in ([lang] if lang else []) + ["en"]]
    def score(t: dict) -> tuple:
        code = (t.get("languageCode") or "").lower()
        rank = next((i for i, w in enumerate(want) if code == w or code.startswith(w + "-")), len(want))
        return (rank, t.get("kind") == "asr")
    return sorted(tracks, key=score)[0]


def _check(url: str, offline: bool, resolver) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if not (host == "youtube.com" or host.endswith(".youtube.com")): raise TranscriptError("YouTube sent a caption link to another site; it was not followed.")
    kw = {"resolver": resolver} if resolver else {}
    try: return check_public_url(url, offline=offline, **kw)
    except EndpointRejected as e: raise TranscriptError(str(e)) from e


async def _get(c: httpx.AsyncClient, method: str, url: str, offline: bool, resolver, **kw) -> str:
    _check(url, offline, resolver)
    try:
        async with c.stream(method, url, **kw) as r:
            if r.status_code == 429: raise TranscriptError("YouTube is limiting requests from this Mac right now. Try again in a few minutes.")
            if r.status_code != 200: raise TranscriptError(f"YouTube answered with an error (HTTP {r.status_code}).")
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > MAX_BYTES: break
            return bytes(buf[:MAX_BYTES]).decode(r.encoding or "utf-8", errors="replace")
    except httpx.TimeoutException as e: raise TranscriptError("YouTube took too long to answer.") from e
    except httpx.HTTPError as e: raise TranscriptError(f"Couldn't reach YouTube ({type(e).__name__}).") from e


def _player_from_page(page: str) -> dict:
    m = _INITIAL.search(page)
    if not m: return {}
    try: return json.loads(m.group(1))
    except ValueError: return {}


async def fetch_transcript(link: str, *, lang: str | None = None, offline: bool = False, timeout: float = 20.0,
                           transport: httpx.AsyncBaseTransport | None = None, resolver=None) -> Transcript:
    vid = video_id(link)
    if not vid: raise TranscriptError("That doesn't look like a YouTube video link.")
    if offline: raise TranscriptError("Offline mode is on, so YouTube can't be reached.")
    async with httpx.AsyncClient(follow_redirects=False, timeout=timeout, transport=transport,
                                 headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8"}) as c:
        page = await _get(c, "GET", f"https://www.youtube.com/watch?v={vid}", offline, resolver)
        player: dict = {}
        key = _KEY.search(page)
        if key:
            try:
                raw = await _get(c, "POST", f"https://www.youtube.com/youtubei/v1/player?key={key.group(1)}", offline, resolver,
                                 json={"context": {"client": {"clientName": "ANDROID", "clientVersion": "20.10.38"}}, "videoId": vid})
                player = json.loads(raw)
            except (TranscriptError, ValueError):
                player = {}
        page_player = _player_from_page(page)
        tracks = ((player.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks") or []
        if not tracks:
            tracks = ((page_player.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks") or []
        details = player.get("videoDetails") or page_player.get("videoDetails") or {}
        status = (player.get("playabilityStatus") or page_player.get("playabilityStatus") or {})
        if not tracks:
            if status.get("status") in ("ERROR", "LOGIN_REQUIRED", "UNPLAYABLE") and not details:
                raise TranscriptError(status.get("reason") and f"YouTube says: {_clean(status['reason'])[:160]}" or "This video isn't available.")
            if "consent.youtube.com" in page or "before you continue" in page.lower():
                raise TranscriptError("YouTube showed a cookie consent page instead of the video, so no captions could be read.")
            raise TranscriptError("This video has no captions or transcript, so there's nothing to read.")
        track = pick_track(tracks, lang)
        url = re.sub(r"&fmt=[^&]*", "", _html.unescape(track.get("baseUrl") or ""))
        if not url: raise TranscriptError("YouTube didn't give a caption link for this video.")
        segs = parse_captions(await _get(c, "GET", url, offline, resolver))
        if not segs: raise TranscriptError("The captions for this video came back empty.")
        name = track.get("name") or {}
        language = name.get("simpleText") or "".join(r.get("text", "") for r in name.get("runs") or []) or track.get("languageCode", "")
        try: dur = int(details.get("lengthSeconds") or 0)
        except (TypeError, ValueError): dur = 0
        return Transcript(video_id=vid, title=_clean(details.get("title") or "") or f"YouTube video {vid}",
                          channel=_clean(details.get("author") or ""), language=_clean(language), auto_generated=track.get("kind") == "asr",
                          duration_s=dur or int(segs[-1][0]), segments=segs)
