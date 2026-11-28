"""Speech engines that run as separate local programs (never imported or linked): sherpa-onnx (Whisper, NVIDIA Parakeet, Piper voices)
and, when the user already has it, whisper.cpp. The app falls back to Apple's on-device speech when none is installed.

Safety: only programs inside ArjunOS's own models folder (downloaded with consent and verified) or a whisper.cpp program found in the
usual install places are run; arguments are a fixed list (no shell); audio and text go through private temporary files that are deleted
straight away; every run has a time limit; nothing touches the network.
"""
from __future__ import annotations
import json, os, re, shutil, subprocess, tempfile, time
from dataclasses import dataclass
from pathlib import Path

WHISPER_CPP_NAMES = ("whisper-cli", "whisper-cpp")
WHISPER_CPP_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
GGML_DIRS = ("~/.cache/whisper.cpp", "~/.cache/whisper", "~/whisper.cpp/models", "/opt/homebrew/share/whisper-cpp", "/opt/homebrew/share/whisper.cpp")
MAX_AUDIO_BYTES = 30 * 1024 * 1024          # ~15 minutes of 16 kHz mono
MAX_SPEAK_CHARS = 4000
STT_TIMEOUT, TTS_TIMEOUT = 180, 120


class VoiceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message); self.status = status


def _first(root: Path, pattern: str) -> Path | None:
    hits = sorted(root.glob(pattern)) if root.is_dir() else []
    return hits[0] if hits else None


@dataclass
class Found:
    sherpa_stt: Path | None = None          # sherpa-onnx-offline
    sherpa_tts: Path | None = None          # sherpa-onnx-offline-tts
    sherpa_lib: Path | None = None
    whisper_cpp: Path | None = None
    ggml_model: Path | None = None
    whisper_onnx: dict | None = None        # encoder/decoder/tokens
    parakeet: dict | None = None            # encoder/decoder/joiner/tokens
    piper_voice: dict | None = None         # model/tokens/data_dir


class VoiceEngines:
    def __init__(self, models_dir: str | Path, settings, *, which=shutil.which, run=subprocess.run, search_dirs=WHISPER_CPP_DIRS, ggml_dirs=GGML_DIRS):
        self.dir, self.settings, self._which, self._run, self._dirs = Path(models_dir), settings, which, run, tuple(search_dirs)
        self._ggml_dirs = tuple(ggml_dirs)

    # ------------------------------------------------------------ what is installed
    def find(self) -> Found:
        f = Found()
        tools = self.dir / "tools" / "sherpa-onnx"
        if (tools / ".complete").is_file():
            f.sherpa_stt = _first(tools, "*/bin/sherpa-onnx-offline")
            f.sherpa_tts = _first(tools, "*/bin/sherpa-onnx-offline-tts")
            f.sherpa_lib = _first(tools, "*/lib")
            for exe in (f.sherpa_stt, f.sherpa_tts):                        # archives made on some systems lose the executable bit
                if exe and not os.access(exe, os.X_OK): os.chmod(exe, 0o755)
        for n in WHISPER_CPP_NAMES:                                       # a whisper.cpp the user installed (e.g. Homebrew)
            p = self._which(n) or next((str(Path(d) / n) for d in self._dirs if (Path(d) / n).is_file()), None)
            if p and os.access(p, os.X_OK): f.whisper_cpp = Path(p); break
        g = self.dir / "stt" / "ggml-base.en.bin"
        if g.is_file(): f.ggml_model = g
        elif f.whisper_cpp:                                               # a model the user already has for whisper.cpp
            for d in self._ggml_dirs:
                hit = _first(Path(d).expanduser(), "ggml-base.en.bin") or _first(Path(d).expanduser(), "ggml-small.en.bin") or _first(Path(d).expanduser(), "ggml-*.bin")
                if hit and hit.stat().st_size > 10_000_000: f.ggml_model = hit; break
        w = self.dir / "stt" / "whisper-base.en"
        if (w / ".complete").is_file():
            enc, dec, tok = _first(w, "*/*-encoder.int8.onnx") or _first(w, "*/*-encoder.onnx"), _first(w, "*/*-decoder.int8.onnx") or _first(w, "*/*-decoder.onnx"), _first(w, "*/*-tokens.txt")
            if enc and dec and tok: f.whisper_onnx = {"encoder": enc, "decoder": dec, "tokens": tok}
        pk = self.dir / "stt" / "parakeet-tdt-0.6b-v2-int8"
        if (pk / ".complete").is_file() and all((pk / n).is_file() for n in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")):
            f.parakeet = {k: pk / f"{k}.int8.onnx" for k in ("encoder", "decoder", "joiner")} | {"tokens": pk / "tokens.txt"}
        v = self.dir / "tts" / "piper-libritts_r-medium"
        if (v / ".complete").is_file():
            m, t, d = _first(v, "*/*.onnx"), _first(v, "*/tokens.txt"), _first(v, "*/espeak-ng-data")
            if m and t and d: f.piper_voice = {"model": m, "tokens": t, "data_dir": d}
        return f

    def status(self) -> dict:
        f, c = self.find(), self.settings.value
        whisper_ready = bool((f.whisper_cpp and f.ggml_model) or (f.sherpa_stt and f.whisper_onnx))
        parakeet_ready = bool(f.sherpa_stt and f.parakeet)
        piper_ready = bool(f.sherpa_tts and f.piper_voice)
        need = lambda *ids: [i for i in ids if i]
        whisper_offer = need("stt.whisper-ggml-base.en") if f.whisper_cpp and not f.ggml_model else need(None if f.sherpa_stt else "tool.sherpa-onnx", None if f.whisper_onnx else "stt.whisper-base.en")
        return {
            "stt": {"setting": c.voice_stt, "active": self.stt_engine(f),
                    "engines": [{"id": "whisper", "title": "Whisper", "ready": whisper_ready, "via": "whisper.cpp" if (f.whisper_cpp and f.ggml_model) else ("sherpa-onnx" if whisper_ready else None),
                                 "whisper_cpp": str(f.whisper_cpp) if f.whisper_cpp else None, "offer": [] if whisper_ready else whisper_offer},
                                {"id": "parakeet", "title": "NVIDIA Parakeet", "ready": parakeet_ready, "via": "sherpa-onnx" if parakeet_ready else None,
                                 "offer": [] if parakeet_ready else need(None if f.sherpa_stt else "tool.sherpa-onnx", None if f.parakeet else "stt.parakeet-tdt-0.6b-v2")},
                                {"id": "apple", "title": "Apple on-device speech", "ready": True, "via": "macOS", "offer": []}]},
            "tts": {"setting": c.voice_tts, "active": self.tts_engine(f), "speak_replies": c.voice_speak_replies,
                    "engines": [{"id": "piper", "title": "Piper", "ready": piper_ready, "via": "sherpa-onnx" if piper_ready else None,
                                 "offer": [] if piper_ready else need(None if f.sherpa_tts else "tool.sherpa-onnx", None if f.piper_voice else "tts.piper-libritts_r-medium")},
                                {"id": "apple", "title": "Apple voices", "ready": True, "via": "macOS", "offer": []}]},
        }

    def stt_engine(self, f: Found | None = None) -> str:
        """The engine push-to-talk uses: the chosen one when it is installed, else the first installed (Whisper, then Parakeet), else Apple."""
        f = f or self.find(); want = self.settings.value.voice_stt
        ok = {"whisper": bool((f.whisper_cpp and f.ggml_model) or (f.sherpa_stt and f.whisper_onnx)), "parakeet": bool(f.sherpa_stt and f.parakeet), "apple": True}
        if want in ok and ok[want]: return want
        return next(e for e in ("whisper", "parakeet", "apple") if ok[e])

    def tts_engine(self, f: Found | None = None) -> str:
        f = f or self.find(); want = self.settings.value.voice_tts
        piper = bool(f.sherpa_tts and f.piper_voice)
        if want == "apple": return "apple"
        return "piper" if piper else "apple"

    # ------------------------------------------------------------ running
    def _env(self, f: Found) -> dict:
        env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "LANG": "en_US.UTF-8"}
        if f.sherpa_lib: env["DYLD_LIBRARY_PATH"] = str(f.sherpa_lib)
        return env

    def transcribe(self, wav: bytes, engine: str | None = None) -> dict:
        if not wav or len(wav) > MAX_AUDIO_BYTES: raise VoiceError(413, "The recording is empty or too long.")
        if wav[:4] != b"RIFF" or wav[8:12] != b"WAVE": raise VoiceError(415, "Send a WAV recording (16 kHz mono works best).")
        f = self.find(); engine = engine or self.stt_engine(f)
        if engine == "apple": raise VoiceError(409, "Apple speech recognition runs in the app, not in the bridge.")
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="arjun-voice-") as td:
            src = Path(td) / "in.wav"; src.write_bytes(wav); os.chmod(src, 0o600)
            if engine == "whisper" and f.whisper_cpp and f.ggml_model:
                args = [str(f.whisper_cpp), "-m", str(f.ggml_model), "-f", str(src), "-nt", "-np", "-l", "en"]
                out = self._exec(args, f, STT_TIMEOUT)
                text = " ".join(l.strip() for l in out.stdout.splitlines() if l.strip())
                via = "whisper.cpp"
            elif engine == "whisper" and f.sherpa_stt and f.whisper_onnx:
                w = f.whisper_onnx
                out = self._exec([str(f.sherpa_stt), f"--whisper-encoder={w['encoder']}", f"--whisper-decoder={w['decoder']}", f"--tokens={w['tokens']}",
                                  "--whisper-language=en", "--num-threads=4", str(src)], f, STT_TIMEOUT)
                text, via = _sherpa_text(out.stdout + "\n" + out.stderr), "sherpa-onnx"
            elif engine == "parakeet" and f.sherpa_stt and f.parakeet:
                p = f.parakeet
                out = self._exec([str(f.sherpa_stt), f"--encoder={p['encoder']}", f"--decoder={p['decoder']}", f"--joiner={p['joiner']}", f"--tokens={p['tokens']}",
                                  "--model-type=nemo_transducer", "--num-threads=4", str(src)], f, STT_TIMEOUT)
                text, via = _sherpa_text(out.stdout + "\n" + out.stderr), "sherpa-onnx"
            else:
                raise VoiceError(409, f"The {engine} engine isn't installed. Settings → Voice can download it.")
        return {"text": text.strip(), "engine": engine, "via": via, "seconds": round(time.monotonic() - t0, 2)}

    def speak(self, text: str) -> bytes:
        text = re.sub(r"\s+", " ", _plain(text)).strip()[:MAX_SPEAK_CHARS]
        if not text: raise VoiceError(400, "Nothing to say.")
        f = self.find()
        if self.tts_engine(f) != "piper": raise VoiceError(409, "No Piper voice is installed; the app speaks with an Apple voice instead.")
        v = f.piper_voice
        with tempfile.TemporaryDirectory(prefix="arjun-voice-") as td:
            out = Path(td) / "out.wav"
            self._exec([str(f.sherpa_tts), f"--vits-model={v['model']}", f"--vits-tokens={v['tokens']}", f"--vits-data-dir={v['data_dir']}",
                        "--num-threads=4", f"--output-filename={out}", text], f, TTS_TIMEOUT)
            if not out.is_file(): raise VoiceError(502, "The voice program did not produce audio.")
            return out.read_bytes()

    def _exec(self, args: list, f: Found, timeout: float):
        try: r = self._run(args, capture_output=True, text=True, timeout=timeout, env=self._env(f), stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired: raise VoiceError(504, "The speech program took too long and was stopped.")
        except OSError as e: raise VoiceError(502, f"The speech program could not start ({e.strerror or type(e).__name__}).")
        if r.returncode != 0: raise VoiceError(502, f"The speech program failed (exit {r.returncode}): {(r.stderr or '').strip()[-300:]}")
        return r


def _sherpa_text(out: str) -> str:
    """sherpa-onnx-offline prints a JSON object per file ({"text": ...}); older builds print the bare text after the file name."""
    for line in reversed(out.splitlines()):
        s = line.strip()
        if s.startswith("{") and '"text"' in s:
            try: return str(json.loads(s).get("text", ""))
            except ValueError: continue
    lines = [l for l in out.splitlines() if l.strip() and not l.startswith(("/", "OfflineRecognizerConfig", "Creating", "Started", "Done", "num threads", "Elapsed", "Real time", "----", "Wave duration"))]
    return lines[-1].strip() if lines else ""


def _plain(md: str) -> str:
    """Markdown -> what should be said: no code blocks, links read as their text, no formatting characters."""
    s = re.sub(r"```.*?```", " (code omitted) ", md or "", flags=re.S)
    s = re.sub(r"`([^`]*)`", r"\1", s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"^\s{0,3}#{1,6}\s*", "", s, flags=re.M)
    s = re.sub(r"[*_~>|]", " ", s)
    s = re.sub(r"\$\$.*?\$\$", " (formula) ", s, flags=re.S)
    return s
