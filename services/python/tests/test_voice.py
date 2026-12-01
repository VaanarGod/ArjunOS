"""Voice engines: detection, engine choice and fallback, fixed-argument program runs (with fake programs), the API, and the downloads."""
import json, os, stat, struct, sys, textwrap
from pathlib import Path
from types import SimpleNamespace
import pytest
from jarvis_bridge.voice.engines import VoiceEngines, VoiceError, WHISPER_SIZES, _sherpa_text, _plain
from jarvis_bridge.settings import BridgeSettings
from jarvis_bridge.downloads.catalog import CATALOG
from jarvis_bridge.downloads.manager import is_pinned_hop


def wav(seconds=0.1) -> bytes:
    n = int(16000 * seconds); data = b"\x00\x00" * n
    return b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16) + b"data" + struct.pack("<I", len(data)) + data


def fake_program(path: Path, body: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    py = path.parent / "py"                                                  # a shebang cannot hold the spaces in "Application Support"
    if not py.exists(): os.symlink(sys.executable, py)
    path.write_text(f"#!{py}\nimport sys, json, os\n" + textwrap.dedent(body)); os.chmod(path, 0o755)


def settings(**kw):
    base = dict(voice_stt="auto", voice_tts="auto", voice_speak_replies=False); base.update(kw)
    return SimpleNamespace(value=SimpleNamespace(**base))


def install_sherpa(models: Path, *, stt=True, tts=True, release="sherpa-onnx-v1.13.8-osx-arm64-shared"):
    root = models / "tools/sherpa-onnx"; (root / f"{release}/lib").mkdir(parents=True)
    if stt: fake_program(root / f"{release}/bin/sherpa-onnx-offline", """
        args = sys.argv[1:]
        assert any(a.startswith("--tokens=") for a in args) and args[-1].endswith(".wav"), args
        open(os.environ.get("HOME") + "/../argv.json" if False else "/dev/null", "w")
        sys.stderr.write("OfflineRecognizerConfig(...)\\n")
        kind = "parakeet" if any(a == "--model-type=nemo_transducer" for a in args) else "whisper"
        print(json.dumps({"lang": "", "text": f" hello from {kind}", "timestamps": []}))
    """)
    if tts: fake_program(root / f"{release}/bin/sherpa-onnx-offline-tts", """
        out = [a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--output-filename=")][0]
        open(out, "wb").write(b"RIFF....WAVE" + sys.argv[-1].encode())
    """)
    (root / ".complete").write_text("{}")


def install_models(models: Path, *, whisper=True, parakeet=True, piper=True):
    if whisper:
        w = models / "stt/whisper-base.en/sherpa-onnx-whisper-base.en"; w.mkdir(parents=True)
        for n in ("base.en-encoder.int8.onnx", "base.en-decoder.int8.onnx", "base.en-tokens.txt"): (w / n).write_text("x")
        (w.parent / ".complete").write_text("{}")
    if parakeet:
        p = models / "stt/parakeet-tdt-0.6b-v2-int8"; p.mkdir(parents=True)
        for n in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"): (p / n).write_text("x")
        (p / ".complete").write_text("{}")
    if piper:
        v = models / "tts/piper-libritts_r-medium/vits-piper-en_US-libritts_r-medium"; (v / "espeak-ng-data").mkdir(parents=True)
        (v / "en_US-libritts_r-medium.onnx").write_text("x"); (v / "tokens.txt").write_text("x"); (v.parent / ".complete").write_text("{}")


def test_sherpa_2_cannot_run_piper_so_apple_speaks_and_the_runtime_is_offered_again(tmp_path):
    install_sherpa(tmp_path, release="sherpa-onnx-v2.0.3-osx-arm64-shared"); install_models(tmp_path)
    s = VoiceEngines(tmp_path, settings(), which=lambda n: None, search_dirs=()).status()
    piper = next(e for e in s["tts"]["engines"] if e["id"] == "piper")
    assert s["tts"]["active"] == "apple" and not piper["ready"] and piper["offer"] == ["tool.sherpa-onnx"]
    assert s["stt"]["active"] == "whisper"                                   # speech input still runs on 2.x


def test_nothing_installed_means_apple_and_offers_downloads(tmp_path):
    ve = VoiceEngines(tmp_path, settings(), which=lambda n: None, search_dirs=())
    s = ve.status()
    assert s["stt"]["active"] == "apple" and s["tts"]["active"] == "apple"
    w = next(e for e in s["stt"]["engines"] if e["id"] == "whisper"); p = next(e for e in s["stt"]["engines"] if e["id"] == "parakeet")
    assert w["offer"] == ["tool.sherpa-onnx", "stt.whisper-base.en"] and p["offer"] == ["tool.sherpa-onnx", "stt.parakeet-tdt-0.6b-v2"]
    assert next(e for e in s["tts"]["engines"] if e["id"] == "piper")["offer"] == ["tool.sherpa-onnx", "tts.piper-libritts_r-medium"]
    with pytest.raises(VoiceError) as e: ve.transcribe(wav(), "whisper")
    assert e.value.status == 409


def test_sherpa_whisper_parakeet_and_piper_run_with_fixed_arguments(tmp_path):
    install_sherpa(tmp_path); install_models(tmp_path)
    ve = VoiceEngines(tmp_path, settings(), which=lambda n: None, search_dirs=())
    assert ve.stt_engine() == "whisper" and ve.tts_engine() == "piper"
    out = ve.transcribe(wav()); assert out == {**out, "text": "hello from whisper", "engine": "whisper", "via": "sherpa-onnx"}
    assert ve.transcribe(wav(), "parakeet")["text"] == "hello from parakeet"
    audio = ve.speak("**Hello** `x` [link](http://e.com)")
    assert audio.startswith(b"RIFF") and b"Hello" in audio and b"**" not in audio and b"http" not in audio
    assert VoiceEngines(tmp_path, settings(voice_stt="parakeet"), which=lambda n: None, search_dirs=()).stt_engine() == "parakeet"
    assert VoiceEngines(tmp_path, settings(voice_tts="apple"), which=lambda n: None, search_dirs=()).tts_engine() == "apple"


def test_chosen_engine_missing_falls_back_to_installed_one(tmp_path):
    install_sherpa(tmp_path); install_models(tmp_path, whisper=False, piper=False)
    ve = VoiceEngines(tmp_path, settings(voice_stt="whisper"), which=lambda n: None, search_dirs=())
    assert ve.stt_engine() == "parakeet" and ve.tts_engine() == "apple"
    with pytest.raises(VoiceError): ve.speak("hi")


def test_whisper_cpp_is_used_when_the_user_has_it(tmp_path):
    exe = tmp_path / "bin/whisper-cli"
    fake_program(exe, """
        a = sys.argv[1:]
        assert a[0] == "-m" and a[2] == "-f" and "-nt" in a, a
        print(" [cpp] hi there ")
    """)
    (tmp_path / "stt").mkdir(); (tmp_path / "stt/ggml-base.en.bin").write_bytes(b"g")
    ve = VoiceEngines(tmp_path, settings(), which=lambda n: str(exe) if n == "whisper-cli" else None, search_dirs=(), ggml_dirs=())
    out = ve.transcribe(wav()); assert out["via"] == "whisper.cpp" and out["text"] == "[cpp] hi there"
    s = VoiceEngines(tmp_path / "other", settings(), which=lambda n: str(exe) if n == "whisper-cli" else None, search_dirs=(), ggml_dirs=()).status()
    assert next(e for e in s["stt"]["engines"] if e["id"] == "whisper")["offer"] == ["stt.whisper-ggml-base.en"]     # just the model


def test_whisper_size_is_chosen_with_fallback_and_language(tmp_path):
    exe = tmp_path / "bin/whisper-cli"
    fake_program(exe, """
        a = sys.argv[1:]
        print(a[1].rsplit("/", 1)[-1] + " " + a[a.index("-l") + 1])
    """)
    (tmp_path / "stt").mkdir(); (tmp_path / "stt/ggml-base.en.bin").write_bytes(b"g")
    mk = lambda **kw: VoiceEngines(tmp_path, settings(**kw), which=lambda n: str(exe) if n == "whisper-cli" else None, search_dirs=(), ggml_dirs=())
    s = mk(voice_whisper_model="large-v3-turbo").status()["stt"]
    assert s["whisper_model"] == "large-v3-turbo" and s["whisper_model_in_use"] == "base.en"          # not downloaded yet: base is used
    assert [m["id"] for m in s["whisper_models"] if m["installed"]] == ["base.en"]
    assert mk(voice_whisper_model="large-v3-turbo").transcribe(wav())["text"] == "ggml-base.en.bin en"
    (tmp_path / "stt/ggml-large-v3-turbo.bin").write_bytes(b"g")
    assert mk(voice_whisper_model="large-v3-turbo").transcribe(wav())["text"] == "ggml-large-v3-turbo.bin auto"
    other = VoiceEngines(tmp_path / "none", settings(voice_whisper_model="medium.en"), which=lambda n: str(exe) if n == "whisper-cli" else None, search_dirs=(), ggml_dirs=())
    assert next(e for e in other.status()["stt"]["engines"] if e["id"] == "whisper")["offer"] == ["stt.whisper-ggml-medium.en"]
    with pytest.raises(ValueError): BridgeSettings(voice_whisper_model="huge").validate()


def test_bad_audio_and_failures_are_clear(tmp_path):
    install_sherpa(tmp_path); install_models(tmp_path)
    ve = VoiceEngines(tmp_path, settings(), which=lambda n: None, search_dirs=())
    for bad, code in ((b"", 413), (b"not a wav at all", 415)):
        with pytest.raises(VoiceError) as e: ve.transcribe(bad)
        assert e.value.status == code
    fake_program(next((tmp_path / "tools/sherpa-onnx").glob("*/bin/sherpa-onnx-offline")), "sys.stderr.write('boom'); sys.exit(3)\n")
    with pytest.raises(VoiceError) as e: ve.transcribe(wav())
    assert e.value.status == 502 and "boom" in str(e.value)


def test_output_parsing_and_speech_text():
    assert _sherpa_text('noise\n{"lang": "", "text": " Hi.", "timestamps": []}\n') == " Hi."
    assert _sherpa_text("/tmp/in.wav\nhello world\n") == "hello world"
    assert "(code omitted)" in _plain("see:\n```py\nprint(1)\n```") and _plain("# Title") == "Title"


def test_voice_catalog_is_pinned_licensed_and_checked():
    items = {i.id: i for i in CATALOG if i.purpose.startswith("speech")}
    assert set(items) == {"tool.sherpa-onnx", "stt.whisper-base.en", "stt.parakeet-tdt-0.6b-v2", "tts.piper-libritts_r-medium", "tts.kokoro-multi-lang-v1_0", "tts.kokoro-multi-lang-v1_0-full"} | {f"stt.whisper-ggml-{w}" for w in WHISPER_SIZES}
    for i in items.values():
        assert i.license and i.size > 0
        urls = [f[0] for f in i.files] if i.kind == "files" else [i.url]
        assert all(is_pinned_hop(u, first=True) for u in urls), i.id
        assert i.sha256 or i.exact_size or (i.kind == "files" and all(f[2] or f[3] for f in i.files)), i.id          # every byte is checked
    pk = items["stt.parakeet-tdt-0.6b-v2"]; assert pk.size == sum(f[3] for f in pk.files) and "CC-BY-4.0" in pk.license


async def test_multi_file_download_verifies_each_file(tmp_path):
    import hashlib, httpx, ipaddress
    from jarvis_bridge.downloads.manager import DownloadManager, Item
    blobs = {"/a/resolve/main/enc.onnx": b"E" * 5000, "/a/resolve/main/tok.txt": b"T" * 10}
    def h(req): b = blobs[req.url.path]; return httpx.Response(200, content=b, headers={"content-length": str(len(b))})
    it = Item("t.many", "files", "Two", "speech_input", "MIT", 5010, dest="stt/two",
              files=(("https://huggingface.co/a/resolve/main/enc.onnx", "enc.onnx", hashlib.sha256(blobs["/a/resolve/main/enc.onnx"]).hexdigest(), 5000),
                     ("https://huggingface.co/a/resolve/main/tok.txt", "tok.txt", "", 10)))
    m = DownloadManager(tmp_path / "models", [it], transport=httpx.MockTransport(h), resolver=lambda h: [ipaddress.ip_address("18.244.202.60")])
    m.start("t.many", consent=True); j = await m.wait("t.many")
    assert j.state == "done" and j.done_bytes == 5010 and await m.installed(it)
    assert (tmp_path / "models/stt/two/enc.onnx").read_bytes() == blobs["/a/resolve/main/enc.onnx"]
    bad = Item("t.bad", "files", "Bad", "speech_input", "MIT", 10, dest="stt/bad", files=(("https://huggingface.co/a/resolve/main/tok.txt", "tok.txt", "0" * 64, 10),))
    m2 = DownloadManager(tmp_path / "m2", [bad], transport=httpx.MockTransport(h), resolver=lambda h: [ipaddress.ip_address("18.244.202.60")])
    m2.start("t.bad", consent=True); j = await m2.wait("t.bad")
    assert j.state == "failed" and not await m2.installed(bad)


async def test_api(tmp_path):
    from test_api import Env
    from mockservers import free_port
    e = Env(tmp_path, free_port())
    e.svc.voice._which, e.svc.voice._dirs = (lambda n: None), ()
    install_sherpa(tmp_path / "models"); install_models(tmp_path / "models")
    async with e.client() as c:
        s = (await c.get("/v1/voice/status")).json(); assert s["stt"]["active"] == "whisper" and s["tts"]["active"] == "piper"
        r = await c.post("/v1/voice/transcribe", content=wav(), headers={"X-Engine": "parakeet"}); assert r.json()["text"] == "hello from parakeet"
        assert (await c.post("/v1/voice/transcribe", content=wav(), headers={"X-Engine": "rm -rf"})).status_code == 422
        r = await c.post("/v1/voice/speak", json={"text": "Hi there"}); assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
        assert (await c.put("/v1/settings", json={"voice_stt": "parakeet", "voice_speak_replies": True})).json()["voice_speak_replies"] is True
        assert (await c.put("/v1/settings", json={"voice_stt": "siri"})).status_code == 422
        assert (await c.put("/v1/settings", json={"voice_whisper_model": "medium.en"})).json()["voice_whisper_model"] == "medium.en"
        assert (await c.put("/v1/settings", json={"voice_whisper_model": "huge"})).status_code == 422
        assert "hello from" not in json.dumps((await c.get("/v1/audit")).json())                      # the words never reach the audit log
