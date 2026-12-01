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
    """A 16-bit mono WAV read once into memory (a one-hour track at 16 kHz is ~115 MB)."""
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

    def rms(self, start: float, end: float) -> float:
        a, b = max(0, int(start * self.rate)), min(len(self.samples), int(end * self.rate))
        if b <= a: return 0.0
        if b - a <= 64_000: part = self.samples[a:b]
        else:                                                              # long windows: 40 evenly spaced 0.1 s blocks are enough
            gap = (b - a - 1600) // 39
            part = array.array("h"); [part.extend(self.samples[a + i * gap: a + i * gap + 1600]) for i in range(40)]
        return math.sqrt(sum(x * x for x in part) / len(part))

    def wav_bytes(self, start: float, end: float) -> bytes:
        a, b = max(0, int(start * self.rate)), min(len(self.samples), int(end * self.rate))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(self.rate); w.writeframes(self.samples[a:b].tobytes())
        return buf.getvalue()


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
    if track.seconds < 0.5 or track.rms(0, track.seconds) < QUIET_RMS / 4: return []
    f = engines.find(); engine = engines.stt_engine(f)
    if engine == "apple":
        raise TranscribeError("Meeting transcripts need a local speech model. Download Whisper in Settings → Voice, then press Try again.")
    if engine == "whisper" and f.whisper_cpp and f.ggml_model:
        lang = "en" if f.ggml_model.name.endswith(".en.bin") else "auto"
        args = [str(f.whisper_cpp), "-m", str(f.ggml_model), "-f", str(track.path), "-np", "-l", lang]
        out = engines._exec(args, f, max(timeout_floor, track.seconds * 2))
        return [Segment(round(a, 2), round(b, 2), speaker, t) for a, b, t in parse_whisper_cpp(out.stdout) if _keep(track, a, b, t)]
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
    lines, last = [], None
    for s in segments:
        stamp = f"{int(s.start // 60):02d}:{int(s.start % 60):02d}"
        if s.speaker == last and lines: lines[-1] += " " + s.text
        else: lines.append(f"[{stamp}] {s.speaker}: {s.text}")
        last = s.speaker
    return "\n".join(lines)
