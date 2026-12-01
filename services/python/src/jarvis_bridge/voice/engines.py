"""Speech engines that run as separate local programs (never imported or linked): sherpa-onnx (Whisper, NVIDIA Parakeet, Piper and Kokoro voices)
and, when the user already has it, whisper.cpp. The app falls back to Apple's on-device speech when none is installed.

Safety: only programs inside ArjunOS's own models folder (downloaded with consent and verified) or a whisper.cpp program found in the
usual install places are run; arguments are a fixed list (no shell); audio and text go through private temporary files that are deleted
straight away; every run has a time limit; nothing touches the network.
"""
from __future__ import annotations
import json, os, re, shutil, subprocess, tempfile, time
from dataclasses import dataclass
from pathlib import Path
from . import kokoro as K

WHISPER_CPP_NAMES = ("whisper-cli", "whisper-cpp")
WHISPER_CPP_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
GGML_DIRS = ("~/.cache/whisper.cpp", "~/.cache/whisper", "~/whisper.cpp/models", "/opt/homebrew/share/whisper-cpp", "/opt/homebrew/share/whisper.cpp")
WHISPER_SIZES = ("base.en", "small.en", "medium.en", "large-v3-turbo", "large-v3")   # smallest first; see downloads/catalog.py WHISPER_GGML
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
    kokoro: dict | None = None              # model/voices/tokens/data_dir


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
            if f.sherpa_tts and _sherpa_major(f.sherpa_tts) >= 2:             # 2.x dropped the built-in espeak-ng, so Piper voices can't
                f.sherpa_tts = None                                           # turn text into phonemes; speech input still works with it
        for n in WHISPER_CPP_NAMES:                                       # a whisper.cpp the user installed (e.g. Homebrew)
            p = self._which(n) or next((str(Path(d) / n) for d in self._dirs if (Path(d) / n).is_file()), None)
            if p and os.access(p, os.X_OK): f.whisper_cpp = Path(p); break
        want = getattr(self.settings.value, "voice_whisper_model", "base.en")
        ours = [self.dir / "stt" / f"ggml-{w}.bin" for w in (want, *WHISPER_SIZES) if w]       # the chosen size, else the smallest we have
        g = next((p for p in ours if p.is_file()), None)
        if g: f.ggml_model = g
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
        for k, full in ((self.dir / "tts" / "kokoro-multi-lang-v1_0-full", True), (self.dir / "tts" / "kokoro-multi-lang-v1_0", False)):   # full model first: faster
            if not (k / ".complete").is_file(): continue
            m, vs, t, d = _first(k, "*/model*.onnx"), _first(k, "*/voices.bin"), _first(k, "*/tokens.txt"), _first(k, "*/espeak-ng-data")
            if m and vs and t and d: f.kokoro = {"model": m, "voices": vs, "tokens": t, "data_dir": d, "lexicon_zh": _first(k, "*/lexicon-zh.txt"), "full": full}; break
        return f

    def status(self) -> dict:
        f, c = self.find(), self.settings.value
        whisper_ready = bool((f.whisper_cpp and f.ggml_model) or (f.sherpa_stt and f.whisper_onnx))
        parakeet_ready = bool(f.sherpa_stt and f.parakeet)
        piper_ready = bool(f.sherpa_tts and f.piper_voice)
        kokoro_ready = bool(f.sherpa_tts and f.kokoro)
        picked = list(getattr(c, "voice_kokoro_list", None) or K.RECOMMENDED)
        kvoice = getattr(c, "voice_kokoro_voice", K.DEFAULT_VOICE)
        need = lambda *ids: [i for i in ids if i]
        whisper_offer = need(f"stt.whisper-ggml-{getattr(c, 'voice_whisper_model', 'base.en')}") if f.whisper_cpp and not f.ggml_model else need(None if f.sherpa_stt else "tool.sherpa-onnx", None if f.whisper_onnx else "stt.whisper-base.en")
        want = getattr(c, "voice_whisper_model", "base.en")
        sizes = [{"id": w, "installed": (self.dir / "stt" / f"ggml-{w}.bin").is_file(), "download": f"stt.whisper-ggml-{w}"} for w in WHISPER_SIZES]
        return {
            "stt": {"setting": c.voice_stt, "active": self.stt_engine(f),
                    "whisper_model": want, "whisper_model_in_use": f.ggml_model.name.removeprefix("ggml-").removesuffix(".bin") if f.ggml_model and f.whisper_cpp else None,
                    "whisper_models": sizes,
                    "engines": [{"id": "whisper", "title": "Whisper", "ready": whisper_ready, "via": "whisper.cpp" if (f.whisper_cpp and f.ggml_model) else ("sherpa-onnx" if whisper_ready else None),
                                 "whisper_cpp": str(f.whisper_cpp) if f.whisper_cpp else None, "offer": [] if whisper_ready else whisper_offer},
                                {"id": "parakeet", "title": "NVIDIA Parakeet", "ready": parakeet_ready, "via": "sherpa-onnx" if parakeet_ready else None,
                                 "offer": [] if parakeet_ready else need(None if f.sherpa_stt else "tool.sherpa-onnx", None if f.parakeet else "stt.parakeet-tdt-0.6b-v2")},
                                {"id": "apple", "title": "Apple on-device speech", "ready": True, "via": "macOS", "offer": []}]},
            "tts": {"setting": c.voice_tts, "active": self.tts_engine(f), "speak_replies": c.voice_speak_replies,
                    "kokoro_voice": kvoice, "speed": getattr(c, "voice_speed", 1.0), "kokoro_voices": [v | {"picked": v["id"] in picked} for v in K.voices()],
                    "engines": [{"id": "kokoro", "title": "Kokoro", "ready": kokoro_ready, "via": "sherpa-onnx" if kokoro_ready else None,
                                 "offer": [] if kokoro_ready else need(None if f.sherpa_tts else "tool.sherpa-onnx", None if f.kokoro else "tts.kokoro-multi-lang-v1_0"),
                                 "full_model": bool(f.kokoro and f.kokoro.get("full")),
                                 "faster": [] if not f.kokoro or f.kokoro.get("full") else ["tts.kokoro-multi-lang-v1_0-full"]},
                                {"id": "piper", "title": "Piper", "ready": piper_ready, "via": "sherpa-onnx" if piper_ready else None,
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
        """The chosen voice engine when it is installed, else the first installed (Kokoro, then Piper), else Apple."""
        f = f or self.find(); want = self.settings.value.voice_tts
        ok = {"kokoro": bool(f.sherpa_tts and f.kokoro), "piper": bool(f.sherpa_tts and f.piper_voice), "apple": True}
        if want == "apple": return "apple"
        if want in ok and ok[want]: return want
        return next(e for e in ("kokoro", "piper", "apple") if ok[e])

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
                lang = "en" if f.ggml_model.name.endswith(".en.bin") else "auto"          # the large models recognise the spoken language
                args = [str(f.whisper_cpp), "-m", str(f.ggml_model), "-f", str(src), "-nt", "-np", "-l", lang]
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

    def speak(self, text: str, voice: str | None = None) -> bytes:
        """WAV audio of `text` in the active local voice. `voice` (a Kokoro voice id) tries that voice instead of the chosen one."""
        text = re.sub(r"\s+", " ", _plain(text)).strip()[:MAX_SPEAK_CHARS]
        if not text: raise VoiceError(400, "Nothing to say.")
        f = self.find()
        engine = "kokoro" if voice and f.sherpa_tts and f.kokoro else self.tts_engine(f)
        if voice and engine != "kokoro": raise VoiceError(409, "Kokoro isn't installed yet. Download it in Settings → Voice.")
        if engine == "apple": raise VoiceError(409, "No local voice is installed; the app speaks with an Apple voice instead.")
        speed = min(1.4, max(0.7, float(getattr(self.settings.value, "voice_speed", 1.0) or 1.0)))    # 1 = normal; higher = faster
        with tempfile.TemporaryDirectory(prefix="arjun-voice-") as td:
            out = Path(td) / "out.wav"
            if engine == "kokoro":
                k, vid = f.kokoro, voice if voice in K.ALL_IDS else getattr(self.settings.value, "voice_kokoro_voice", K.DEFAULT_VOICE)
                vid = vid if vid in K.ALL_IDS else K.DEFAULT_VOICE
                try: table = K.blend_file(k["voices"], vid) if vid in K.BLENDS else k["voices"]
                except (OSError, ValueError) as e: raise VoiceError(502, f"Couldn't prepare the {vid} voice ({e}).")
                args = [str(f.sherpa_tts), f"--kokoro-model={k['model']}", f"--kokoro-voices={table}", f"--kokoro-tokens={k['tokens']}",
                        f"--kokoro-data-dir={k['data_dir']}", f"--kokoro-lang={K.lang(vid)}", f"--sid={K.sid(vid)}",
                        f"--kokoro-length-scale={K.length(vid) / speed:.3f}"]
                if K.lang(vid) == "zh" and k.get("lexicon_zh"): args.append(f"--kokoro-lexicon={k['lexicon_zh']}")     # Chinese is read with the package's lexicon
            else:
                v = f.piper_voice
                args = [str(f.sherpa_tts), f"--vits-model={v['model']}", f"--vits-tokens={v['tokens']}", f"--vits-data-dir={v['data_dir']}",
                        f"--vits-length-scale={1 / speed:.3f}"]
            said = " " + text if text.startswith("-") else text                  # never read as one of the program's own options
            self._exec([*args, "--num-threads=4", f"--output-filename={out}", said], f, TTS_TIMEOUT)
            if not out.is_file(): raise VoiceError(502, "The voice program did not produce audio.")
            return out.read_bytes()

    def _exec(self, args: list, f: Found, timeout: float):
        try: r = self._run(args, capture_output=True, text=True, timeout=timeout, env=self._env(f), stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired: raise VoiceError(504, "The speech program took too long and was stopped.")
        except OSError as e: raise VoiceError(502, f"The speech program could not start ({e.strerror or type(e).__name__}).")
        if r.returncode != 0: raise VoiceError(502, f"The speech program failed (exit {r.returncode}): {(r.stderr or '').strip()[-300:]}")
        return r


def _sherpa_major(exe: Path) -> int:
    """The sherpa-onnx major version from its release folder name (sherpa-onnx-v1.13.8-osx-arm64-shared); 0 when unknown."""
    m = re.search(r"sherpa-onnx-v(\d+)\.", str(exe))
    return int(m.group(1)) if m else 0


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
