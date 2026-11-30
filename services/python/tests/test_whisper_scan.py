"""Settings → Voice → Whisper on this Mac: the scan finds programs, models, Python packages and apps, and never runs them."""
import os
from jarvis_bridge.voice.whisper_scan import scan


def _exe(p, data=b"#!/bin/sh\nexit 0\n"):
    p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data); p.chmod(0o755); return p


def test_scan_finds_every_kind_and_marks_the_one_in_use(tmp_path, monkeypatch):
    home = tmp_path / "home"; models = tmp_path / "models"
    monkeypatch.setenv("PATH", str(tmp_path / "pathbin"))
    cli = _exe(tmp_path / "pathbin" / "whisper-cli", b"#!/bin/sh\ntouch " + str(tmp_path / "RAN").encode() + b"\n")
    (home / ".cache" / "whisper").mkdir(parents=True)
    (home / ".cache" / "whisper" / "small.en.pt").write_bytes(b"x" * 10)
    used = home / ".cache" / "whisper.cpp" / "ggml-base.en.bin"; used.parent.mkdir(parents=True); used.write_bytes(b"x" * 100)
    src = home / "whisper.cpp"; (src / "models").mkdir(parents=True); (src / "CMakeLists.txt").write_text("")
    (src / "models" / "ggml-large-v3-turbo.bin").write_bytes(b"x" * 5); _exe(src / "build" / "bin" / "whisper-cli")
    (models / "stt" / "whisper-base.en").mkdir(parents=True); (models / "stt" / "ggml-medium.en.bin").write_bytes(b"y" * 7)
    hub = home / ".cache" / "huggingface" / "hub" / "models--openai--whisper-large-v3"; hub.mkdir(parents=True); (hub / "w").write_bytes(b"z" * 3)
    site = home / "Library" / "Python" / "3.12" / "lib" / "python" / "site-packages"
    (site / "whisper").mkdir(parents=True); (site / "whisper" / "__init__.py").write_text("")
    (site / "faster_whisper").mkdir(); (site / "faster_whisper" / "__init__.py").write_text("")
    (home / "Applications" / "MacWhisper.app").mkdir(parents=True)

    out = scan(models, home=str(home), in_use={"program": cli, "model": used})
    by = {(i["kind"], i["name"]): i for i in out["items"]}
    paths = {i["path"]: i for i in out["items"]}
    assert paths[str(cli)]["in_use"]
    assert by[("model", "ggml base.en")]["in_use"] and by[("model", "ggml base.en")]["size"] == 100
    assert ("model", "OpenAI small.en") in by
    assert ("model", "ggml large-v3-turbo") in by and ("source", "whisper.cpp source folder") in by
    assert any(i["path"].endswith("build/bin/whisper-cli") for i in out["items"])
    assert by[("model", "ggml medium.en")]["source"] == "ArjunOS" and ("model", "sherpa-onnx base.en") in by
    assert ("model", "openai/whisper-large-v3") in by
    assert ("python", "OpenAI Whisper (Python)") in by and ("python", "faster-whisper (Python)") in by
    assert ("app", "MacWhisper") in by
    assert out["counts"]["model"] >= 5
    assert not (tmp_path / "RAN").exists(), "the scan must never run what it finds"
    assert sum(1 for i in out["items"] if i["in_use"]) == 2
    assert not any("for-tests" in i["name"] for i in out["items"])


def test_scan_of_an_empty_home_is_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    out = scan(tmp_path / "m", home=str(tmp_path / "h"))
    assert all(i["source"] in ("Homebrew", "Installed", "whisper.cpp", "App") for i in out["items"])   # only system-wide installs, if any
