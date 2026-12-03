# SPDX-License-Identifier: AGPL-3.0-only
"""Turn the two recorded tracks (you.wav = the microphone, others.wav = the Mac's sound) into one timed, labelled transcript.

whisper.cpp reads a whole track at once with timestamps. Without it, the track is cut into ~28 s pieces for whichever local engine is
installed (sherpa-onnx Whisper or Parakeet). Silent stretches are skipped (Whisper invents "Thank you." on silence), and when the Mac
played the call through its speakers the microphone hears the others too: a "You" line that repeats an overlapping "Others" line is dropped.
"""
from __future__ import annotations
import array, difflib, io, math, re, wave
from dataclasses import asdict, dataclass
from pathlib import Path

CHUNK_SECONDS = 28
GAP_SECONDS = 1.0                      # silence between the joined stretches with sound sent to whisper.cpp
QUIET_RMS = 120                        # int16 RMS below this is treated as silence (a quiet room is ~20-80)
_TS = re.compile(r"^\[(\d+):(\d+):(\d+(?:\.\d+)?)\s*-->\s*(\d+):(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$")
_NOISE = re.compile(r"^\s*[\[(][^\])]*[\])]\s*$")          # [BLANK_AUDIO], (music), [Silence] ...


class TranscribeError(Exception):
    pass


@dataclass
class Segment:
    start: float
    end: float
    speaker: str
    text: str

    def as_dict(self) -> dict: return asdict(self)


class Track:
    """A 16-bit mono WAV read once into memory (a one-hour track at 16 kHz is ~115 MB). No length limit."""
    def __init__(self, path: Path):
        try:
            with wave.open(str(path), "rb") as w:
                if w.getsampwidth() != 2: raise TranscribeError(f"{path.name} is not 16-bit audio.")
                self.rate, self.channels = w.getframerate(), w.getnchannels()
                raw = w.readframes(w.getnframes())
        except (wave.Error, EOFError) as e: raise TranscribeError(f"{path.name} is not a readable WAV file ({e}).")
        s = array.array("h"); s.frombytes(raw[: len(raw) - len(raw) % 2])
        if self.channels > 1: s = array.array("h", s[:: self.channels])
        self.samples, self.path = s, path

    @property
    def seconds(self) -> float: return len(self.samples) / self.rate if self.rate else 0.0

    def rms(self, start: float, end: float, fine: bool = False) -> float:
        a, b = max(0, int(start * self.rate)), min(len(self.samples), int(end * self.rate))
        if b <= a: return 0.0
        step = max(1, (b - a) // (1000 if fine else 64_000))                                   # long windows: every n-th sample across the WHOLE window
        part = self.samples[a:b:step]                                      # (a few sampled blocks could all land in a pause)
        return math.sqrt(sum(x * x for x in part) / len(part))

    def has_sound(self, window: float = 30.0) -> bool:
        """True if any stretch of the track is louder than silence: a long meeting where you speak rarely still counts."""
        t = 0.0
        while t < self.seconds:
            if self.rms(t, min(self.seconds, t + window)) >= QUIET_RMS / 4: return True
            t += window
        return False

    def write_regions(self, path: Path, regions: list, gap: float = GAP_SECONDS) -> list:
        """Writes only `regions` (call seconds) to `path`, with `gap` s of silence between; returns (start in file, start in call, length)."""
        spans, pos, pad = [], 0.0, array.array("h", bytes(int(gap * self.rate) * 2))
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(self.rate)
            for a, b in regions:
                part = self.samples[int(a * self.rate): int(b * self.rate)]
                w.writeframes(part.tobytes()); spans.append((pos, a, len(part) / self.rate)); pos += len(part) / self.rate
                w.writeframes(pad.tobytes()); pos += gap
        path.chmod(0o600)
        return spans

    def wav_bytes(self, start: float, end: float) -> bytes:
        a, b = max(0, int(start * self.rate)), min(len(self.samples), int(end * self.rate))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(self.rate); w.writeframes(self.samples[a:b].tobytes())
        return buf.getvalue()


def voiced_regions(track: Track, frame: float = 0.5, pad: float = 1.0, join_gap: float = 3.0) -> list:
    """(start, end) seconds of the parts with sound, padded and joined when close; scans the whole track, however long."""
    loud, t = [], 0.0
    while t < track.seconds:
        if track.rms(t, min(track.seconds, t + frame), fine=True) >= QUIET_RMS: loud.append(t)
        t += frame
    out = []
    for t in loud:
        a, b = max(0.0, t - pad), min(track.seconds, t + frame + pad)
        if out and a - out[-1][1] <= join_gap: out[-1][1] = max(out[-1][1], b)
        else: out.append([a, b])
    return [(round(a, 3), round(b, 3)) for a, b in out]


def _to_call_span(spans: list, a: float, b: float) -> tuple:
    """A line's times in the joined file → times in the call, kept inside the stretch the line starts in
    (whisper often stretches a line's end over the gap to the next stretch, which may be minutes later in the call)."""
    best = spans[0] if spans else (0.0, 0.0, 0.0)
    for s in spans:
        if s[0] <= a: best = s
        else: break
    pos, start, length = best
    clamp = lambda t: start + min(max(0.0, t - pos), length)
    return clamp(a), max(clamp(a), clamp(b))


def parse_whisper_cpp(out: str) -> list:
    """whisper-cli's default stdout: `[00:00:01.000 --> 00:00:04.500]   text`."""
    rows = []
    for line in out.splitlines():
        m = _TS.match(line.strip())
        if not m: continue
        h1, m1, s1, h2, m2, s2, text = m.groups()
        rows.append((int(h1) * 3600 + int(m1) * 60 + float(s1), int(h2) * 3600 + int(m2) * 60 + float(s2), text.strip()))
    return rows


def _keep(track: Track, start: float, end: float, text: str) -> bool:
    return bool(text) and not _NOISE.match(text) and track.rms(start, end) >= QUIET_RMS


def transcribe_track(engines, track: Track, speaker: str, *, timeout_floor: float = 600) -> list:
    """Segments for one track, using the local engine the Voice settings picked (Apple speech can't run here)."""
    if track.seconds < 0.5 or not track.has_sound(): return []
    f = engines.find(); engine = engines.stt_engine(f)
    if engine == "apple":
        raise TranscribeError("Meeting transcripts need a local speech model. Download Whisper in Settings → Voice, then press Try again.")
    if engine == "whisper" and f.whisper_cpp and f.ggml_model:
        # whisper.cpp on a whole long call skips speech that follows minutes of silence (seen on a 70-minute test: 2 of 5 lines lost).
        # So only the stretches with sound go in, joined with short gaps, and the times are mapped back to the call's clock.
        regions = voiced_regions(track)
        if not regions: return []
        voiced = track.path.with_name(track.path.stem + ".voiced.wav")
        spans = track.write_regions(voiced, regions)
        try:
            lang = "en" if f.ggml_model.name.endswith(".en.bin") else "auto"
            args = [str(f.whisper_cpp), "-m", str(f.ggml_model), "-f", str(voiced), "-np", "-l", lang]
            out = engines._exec(args, f, max(timeout_floor, sum(b - a for a, b in regions) * 3))   # no cap on call length
        finally: voiced.unlink(missing_ok=True)
        segs = []
        for a, b, t in parse_whisper_cpp(out.stdout):
            a2, b2 = _to_call_span(spans, a, b)
            if _keep(track, a2, b2, t): segs.append(Segment(round(a2, 2), round(b2, 2), speaker, t))
        return segs
    segs, t = [], 0.0
    while t < track.seconds:                                           # sherpa-onnx engines: one short piece at a time
        end = min(track.seconds, t + CHUNK_SECONDS)
        if track.rms(t, end) >= QUIET_RMS:
            text = (engines.transcribe(track.wav_bytes(t, end), engine).get("text") or "").strip()
            if _keep(track, t, end, text): segs.append(Segment(round(t, 2), round(end, 2), speaker, text))
        t = end
    return segs


def _norm(s: str) -> str: return re.sub(r"[^a-z0-9 ]", "", s.lower())


def merge(you: list, others: list) -> list:
    """One timeline. Drops your lines that only echo what the others said (speakers, no headphones)."""
    kept = []
    for y in you:
        echo = any(o.start < y.end + 1 and y.start < o.end + 1 and difflib.SequenceMatcher(None, _norm(y.text), _norm(o.text)).ratio() > 0.6 for o in others)
        if not echo: kept.append(y)
    return sorted(kept + list(others), key=lambda s: (s.start, s.speaker))


def to_markdown(segments: list) -> str:
    lines, last, last_end = [], None, 0.0
    for s in segments:
        stamp = f"{int(s.start // 60):02d}:{int(s.start % 60):02d}"
        if s.speaker == last and lines and s.start - last_end < 30: lines[-1] += " " + s.text   # a long pause starts a new line
        else: lines.append(f"[{stamp}] {s.speaker}: {s.text}")
        last, last_end = s.speaker, s.end
    return "\n".join(lines)
