"""Finds every Whisper installation on this Mac, for Settings → Voice → "Whisper on this Mac".

Read-only: it looks at well-known places (Homebrew, PATH folders, whisper.cpp source builds, model caches, Python site-packages,
apps in /Applications and ArjunOS's own models folder). It never runs, changes or deletes anything it finds, and it never walks the
whole disk, so a scan takes well under a second.
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

PROGRAM_NAMES = ("whisper-cli", "whisper-cpp", "whisper-server", "whisper-stream", "whisper", "faster-whisper", "whisperx", "mlx_whisper", "insanely-fast-whisper")
PROGRAM_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin", "~/bin", "/opt/local/bin")
SOURCE_BUILDS = ("~/whisper.cpp", "~/src/whisper.cpp", "~/Developer/whisper.cpp", "~/Downloads/whisper.cpp", "~/code/whisper.cpp", "~/projects/whisper.cpp")
MODEL_DIRS = ("~/.cache/whisper.cpp", "~/.cache/whisper", "~/.cache/whisper-cpp", "/opt/homebrew/share/whisper-cpp", "/opt/homebrew/share/whisper.cpp",
              "/usr/local/share/whisper-cpp", "~/Library/Application Support/MacWhisper/models", "~/Library/Application Support/whisper")
PY_SITE_GLOBS = ("~/Library/Python/3.*/lib/python/site-packages", "/opt/homebrew/lib/python3.*/site-packages", "/usr/local/lib/python3.*/site-packages",
                 "/Library/Frameworks/Python.framework/Versions/3.*/lib/python3.*/site-packages", "~/.pyenv/versions/*/lib/python3.*/site-packages",
                 "~/.local/pipx/venvs/*/lib/python3.*/site-packages", "~/miniconda3/lib/python3.*/site-packages", "~/anaconda3/lib/python3.*/site-packages")
PY_PACKAGES = {"whisper": "OpenAI Whisper (Python)", "faster_whisper": "faster-whisper (Python)", "whisperx": "WhisperX (Python)",
               "mlx_whisper": "MLX Whisper (Python)", "whisper_cpp_python": "whisper.cpp bindings (Python)", "pywhispercpp": "pywhispercpp (Python)"}
APP_DIRS = ("/Applications", "~/Applications")
MAX_ITEMS = 200


def _size(p: Path) -> int:
    try:
        if p.is_file(): return p.stat().st_size
        total = 0
        for root, _dirs, files in os.walk(p):
            for f in files:
                try: total += os.lstat(os.path.join(root, f)).st_size
                except OSError: pass
            if total > 50_000_000_000: break
        return total
    except OSError:
        return 0


def _py_label(site: str) -> str:
    """'Python 3.12' from a site-packages path (…/python3.12/site-packages or ~/Library/Python/3.14/lib/python/site-packages)."""
    import re
    m = re.search(r"python(3\.\d+)", site) or re.search(r"/Python/(3\.\d+)/", site) or re.search(r"/versions/(3\.\d+)", site)
    return f"Python {m.group(1)}" if m else "Python"


def _model_label(name: str) -> str:
    n = name.lower()
    for size in ("large-v3-turbo", "large-v3", "large-v2", "large", "medium.en", "medium", "small.en", "small", "base.en", "base", "tiny.en", "tiny"):
        if size in n: return size
    return name


def scan(models_dir: str | Path | None = None, *, home: str | None = None, in_use: dict | None = None) -> dict:
    """Returns {"items": [...], "counts": {...}}. Each item: kind (program | model | python | app | source), name, path, size, source, in_use."""
    home = home or os.path.expanduser("~")
    ex = lambda p: Path(p.replace("~", home, 1) if p.startswith("~") else p)
    in_use = in_use or {}
    used = {str(Path(v)) for v in in_use.values() if v}
    items: list[dict] = []
    seen: set[str] = set()

    def add(kind: str, name: str, path: Path, source: str, size: int | None = None):
        try: real = str(path.resolve())
        except OSError: real = str(path)
        if real in seen or len(items) >= MAX_ITEMS: return
        seen.add(real)
        items.append({"kind": kind, "name": name, "path": str(path), "size": _size(path) if size is None else size, "source": source,
                      "in_use": str(path) in used or real in used})

    def source_of(p: Path) -> str:
        r = str(p.resolve()) if p.exists() else str(p)
        if "/Cellar/" in r or r.startswith("/opt/homebrew/") or "/homebrew/" in r: return "Homebrew"
        if models_dir and r.startswith(str(Path(models_dir).resolve())): return "ArjunOS"
        if "/.cache/huggingface/" in r: return "Hugging Face cache"
        if "whisper.cpp" in r: return "whisper.cpp"
        return "Installed"

    # 1. programs on PATH and in the usual folders
    dirs = [ex(d) for d in PROGRAM_DIRS] + [Path(d) for d in os.environ.get("PATH", "").split(":") if d]
    for d in dirs:
        for n in PROGRAM_NAMES:
            p = d / n
            if p.is_file() and os.access(p, os.X_OK): add("program", n, p, source_of(p), size=p.stat().st_size)
    # Homebrew keeps every installed version in the Cellar
    for cellar in ("/opt/homebrew/Cellar", "/usr/local/Cellar"):
        for pkg in ("whisper-cpp", "openai-whisper"):
            for ver in sorted(glob.glob(f"{cellar}/{pkg}/*")):
                add("source", f"{pkg} {Path(ver).name}", Path(ver), "Homebrew")
    # 2. whisper.cpp source builds (their programs and models)
    for b in SOURCE_BUILDS:
        root = ex(b)
        if not (root / "CMakeLists.txt").is_file() and not (root / "Makefile").is_file(): continue
        add("source", "whisper.cpp source folder", root, "whisper.cpp")
        for prog in ("build/bin/whisper-cli", "build/bin/main", "build/bin/whisper-server", "main"):
            p = root / prog
            if p.is_file() and os.access(p, os.X_OK): add("program", p.name, p, "whisper.cpp build", size=p.stat().st_size)
        for m in sorted((root / "models").glob("ggml-*.bin")): add("model", f"ggml {_model_label(m.name)}", m, "whisper.cpp")
    # 3. models: ggml (whisper.cpp), .pt (OpenAI), Core ML encoders
    for d in [ex(x) for x in MODEL_DIRS]:
        if not d.is_dir(): continue
        for m in sorted(d.glob("ggml-*.bin")): add("model", f"ggml {_model_label(m.name)}", m, source_of(m))
        for m in sorted(d.glob("*.pt")): add("model", f"OpenAI {_model_label(m.stem)}", m, "OpenAI Whisper cache")
        for m in sorted(d.glob("*-encoder.mlmodelc")): add("model", f"Core ML encoder {_model_label(m.name)}", m, source_of(m))
        for m in sorted(d.glob("*.bin")):
            if not m.name.startswith(("ggml-", "for-tests")): add("model", m.name, m, source_of(m))
    hub = ex("~/.cache/huggingface/hub")
    if hub.is_dir():
        for m in sorted(hub.glob("models--*[Ww]hisper*")):
            add("model", m.name.removeprefix("models--").replace("--", "/"), m, "Hugging Face cache")
    # ArjunOS's own downloads
    if models_dir:
        stt = Path(models_dir) / "stt"
        if stt.is_dir():
            for m in sorted(stt.glob("ggml-*.bin")): add("model", f"ggml {_model_label(m.name)}", m, "ArjunOS")
            for m in sorted(stt.glob("whisper-*")):
                if m.is_dir(): add("model", f"sherpa-onnx {_model_label(m.name)}", m, "ArjunOS")
    # 4. Python packages
    for g in PY_SITE_GLOBS:
        for site in sorted(glob.glob(str(ex(g)))):
            for pkg, label in PY_PACKAGES.items():
                p = Path(site) / pkg
                if (p / "__init__.py").is_file(): add("python", label, p, _py_label(site))
    # 5. apps with Whisper in their name (MacWhisper, Whisper Transcription, …)
    for d in APP_DIRS:
        for a in sorted(glob.glob(str(ex(d) / "*[Ww]hisper*.app"))): add("app", Path(a).stem, Path(a), "App")

    counts: dict = {}
    for i in items: counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    return {"items": items, "counts": counts, "total_bytes": sum(i["size"] for i in items if i["kind"] in ("model", "program", "app"))}
