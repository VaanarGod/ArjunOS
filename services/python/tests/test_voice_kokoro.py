"""Kokoro voices: detection, engine choice (Kokoro before Piper), the chosen voice and language, previews, settings and the phone's view."""
import json
from pathlib import Path
import pytest
from test_voice import install_sherpa, install_models, settings, fake_program
from jarvis_bridge.voice.engines import VoiceEngines, VoiceError
from jarvis_bridge.voice import kokoro as K
from jarvis_bridge.settings import BridgeSettings


def install_kokoro(models: Path):
    k = models / "tts/kokoro-multi-lang-v1_0/kokoro-int8-multi-lang-v1_0"; (k / "espeak-ng-data").mkdir(parents=True)
    for n in ("model.int8.onnx", "voices.bin", "tokens.txt", "lexicon-zh.txt"): (k / n).write_text("x")
    (k.parent / ".complete").write_text("{}")


def argv_recording_tts(models: Path):
    """A fake sherpa-onnx-offline-tts that writes its arguments into the WAV so a test can read them back."""
    exe = next((models / "tools/sherpa-onnx").glob("*/bin/sherpa-onnx-offline-tts"))
    fake_program(exe, """
        out = [a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--output-filename=")][0]
        open(out, "wb").write(b"RIFF" + json.dumps(sys.argv[1:]).encode())
    """)


def args_of(wav: bytes) -> list: return json.loads(wav[4:])


def test_voice_list_matches_the_package():
    vs = K.voices()
    assert len(vs) == 55 and vs[0]["id"] == "xm_jarvis" and vs[0]["sid"] == 53 and vs[0]["blend"] == "Fable 60% + Lewis 40%"
    assert vs[4]["id"] == "af_heart" and vs[4]["sid"] == 3 and vs[4]["language"] == "English (US)"
    assert all(v in K.ALL_IDS for v in K.RECOMMENDED) and K.lang("xm_jarvis") == "en" and K.length("xm_jarvis") > 1 and K.lang("bf_emma") == "en" and K.lang("nope") == "en-us"


def test_kokoro_is_preferred_and_speaks_the_chosen_voice(tmp_path):
    install_sherpa(tmp_path); install_models(tmp_path); install_kokoro(tmp_path); argv_recording_tts(tmp_path)
    ve = VoiceEngines(tmp_path, settings(voice_kokoro_voice="bm_george"), which=lambda n: None, search_dirs=())
    assert ve.tts_engine() == "kokoro"
    a = args_of(ve.speak("Hello"))
    assert f"--sid={K.VOICE_IDS.index('bm_george')}" in a and "--kokoro-lang=en" in a and any(x.startswith("--kokoro-voices=") for x in a)
    assert a[-1] == "Hello"
    p = args_of(ve.speak("Hola", voice="ef_dora"))                                     # a preview of another voice
    assert f"--sid={K.VOICE_IDS.index('ef_dora')}" in p and "--kokoro-lang=es" in p
    z = args_of(ve.speak("你好", voice="zf_xiaoxiao")); assert "--kokoro-lang=zh" in z and any(x.startswith("--kokoro-lexicon=") for x in z)
    assert args_of(ve.speak("--output-filename=/tmp/x"))[-1] == " --output-filename=/tmp/x"     # never read as an option
    piper = VoiceEngines(tmp_path, settings(voice_tts="piper"), which=lambda n: None, search_dirs=())
    assert piper.tts_engine() == "piper" and any(x.startswith("--vits-model=") for x in args_of(piper.speak("hi")))


def test_status_offers_the_download_and_lists_picked_voices(tmp_path):
    install_sherpa(tmp_path); install_models(tmp_path, piper=False)
    ve = VoiceEngines(tmp_path, settings(voice_kokoro_list=["af_sky"]), which=lambda n: None, search_dirs=())
    t = ve.status()["tts"]; k = next(e for e in t["engines"] if e["id"] == "kokoro")
    assert t["active"] == "apple" and k["offer"] == ["tts.kokoro-multi-lang-v1_0"] and not k["ready"]
    assert [v["id"] for v in t["kokoro_voices"] if v["picked"]] == ["af_sky"] and t["kokoro_voice"] == "xm_jarvis"
    with pytest.raises(VoiceError): ve.speak("hi", voice="af_sky")
    install_kokoro(tmp_path)
    assert ve.status()["tts"]["active"] == "kokoro"
    none_picked = VoiceEngines(tmp_path, settings(), which=lambda n: None, search_dirs=()).status()["tts"]
    assert {v["id"] for v in none_picked["kokoro_voices"] if v["picked"]} == set(K.RECOMMENDED)


def test_settings_check_kokoro_values():
    assert BridgeSettings(voice_kokoro_voice="xm_jarvis", voice_speed=0.9).validate().voice_speed == 0.9
    s = BridgeSettings(voice_tts="kokoro", voice_kokoro_voice="jf_alpha", voice_kokoro_list=["af_sky", "af_sky", "zf_xiaobei"]).validate()
    assert s.voice_kokoro_list == ["af_sky", "zf_xiaobei"]
    for bad in (dict(voice_kokoro_voice="xx_nobody"), dict(voice_kokoro_list=["nope"]), dict(voice_tts="robot"), dict(voice_speed=3)):
        with pytest.raises(ValueError): BridgeSettings(**bad).validate()


def test_jarvis_blend_is_written_into_a_copy_and_spoken_with_its_own_speed(tmp_path):
    import array
    install_sherpa(tmp_path); install_models(tmp_path, piper=False); install_kokoro(tmp_path); argv_recording_tts(tmp_path)
    vb = next(tmp_path.glob("tts/kokoro-multi-lang-v1_0/*/voices.bin"))
    n = K.STYLE_FLOATS; table = array.array("f", [0.0]) * (len(K.VOICE_IDS) * n)
    fab, lew = K.VOICE_IDS.index("bm_fable"), K.VOICE_IDS.index("bm_lewis")
    table[fab * n:(fab + 1) * n] = array.array("f", [1.0]) * n; table[lew * n:(lew + 1) * n] = array.array("f", [2.0]) * n
    vb.write_bytes(table.tobytes()); original = vb.read_bytes()
    ve = VoiceEngines(tmp_path, settings(voice_speed=1.2), which=lambda n: None, search_dirs=())        # default voice = Jarvis
    a = args_of(ve.speak("Good evening"))
    used = Path(next(x for x in a if x.startswith("--kokoro-voices=")).split("=", 1)[1])
    assert used != vb and vb.read_bytes() == original and f"--sid={K.SLOT}" in a and "--kokoro-lang=en" in a
    mixed = array.array("f"); mixed.frombytes(used.read_bytes())
    assert abs(mixed[K.SLOT * n] - 1.4) < 1e-5 and mixed[fab * n] == 1.0                       # 0.6*1 + 0.4*2, other voices untouched
    assert f"--kokoro-length-scale={1.08 / 1.2:.3f}" in a
    assert K.blend_file(vb, "xm_jarvis") == used                                                # made once
    vb.write_bytes(b"short")
    with pytest.raises(VoiceError): ve.speak("hi", voice="xm_jarvis") if not used.unlink() else None


def test_full_model_is_preferred_once_installed(tmp_path):
    install_sherpa(tmp_path); install_models(tmp_path, piper=False); install_kokoro(tmp_path); argv_recording_tts(tmp_path)
    ve = VoiceEngines(tmp_path, settings(voice_kokoro_voice="bm_george"), which=lambda n: None, search_dirs=())
    k = next(e for e in ve.status()["tts"]["engines"] if e["id"] == "kokoro")
    assert not k["full_model"] and k["faster"] == ["tts.kokoro-multi-lang-v1_0-full"]
    full = tmp_path / "tts/kokoro-multi-lang-v1_0-full/kokoro-multi-lang-v1_0"; (full / "espeak-ng-data").mkdir(parents=True)
    for n in ("model.onnx", "voices.bin", "tokens.txt"): (full / n).write_text("x")
    (full.parent / ".complete").write_text("{}")
    k = next(e for e in ve.status()["tts"]["engines"] if e["id"] == "kokoro")
    assert k["full_model"] and k["faster"] == []
    assert any(x.endswith("kokoro-multi-lang-v1_0/model.onnx") for x in args_of(ve.speak("Hello")))
