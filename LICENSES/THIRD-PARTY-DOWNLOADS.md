# Models and tools ArjunOS can download

None of these is bundled with the app. Each one is fetched only after you agree in the app's download sheet, from a pinned source, and is
checked against its published SHA-256 or exact size. Settings → Downloads lists what is installed and deletes it.
The source of truth is `services/python/src/jarvis_bridge/downloads/catalog.py`.

| Item | Used for | License | Source |
|---|---|---|---|
| nomic-embed-text | Semantic search | Apache-2.0 (Nomic AI) | Ollama library, pulled by your local Ollama |
| Qwen2.5-VL 7B | Reading scanned pages | Apache-2.0 (Alibaba Qwen) | Ollama library |
| Qwen2.5-VL 3B | Reading scanned pages | Qwen Research License: **non-commercial use only** | Ollama library |
| Llama 3.2 Vision 11B | Reading scanned pages | Llama 3.2 Community License (Meta) | Ollama library |
| sherpa-onnx v2.0.3 (osx-arm64, shared) | Runs the speech models | Apache-2.0 (k2-fsa) | github.com/k2-fsa/sherpa-onnx releases |
| Whisper base.en (sherpa-onnx export) | Speech to text | MIT (OpenAI) | github.com/k2-fsa/sherpa-onnx releases (asr-models) |
| Whisper base.en (ggml, for whisper.cpp) | Speech to text | MIT (OpenAI; whisper.cpp MIT) | huggingface.co/ggerganov/whisper.cpp |
| NVIDIA Parakeet TDT 0.6B v2 (int8 ONNX) | Speech to text | CC-BY-4.0 (NVIDIA) — attribution: "parakeet-tdt-0.6b-v2 by NVIDIA, https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2" | huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8 |
| Piper voice en_US-libritts_r-medium | Spoken replies | Voice: CC-BY-4.0 (LibriTTS-R dataset); Piper: MIT; the archive's espeak-ng data: GPL-3.0 (used only by the separate sherpa-onnx program) | github.com/k2-fsa/sherpa-onnx releases (tts-models) |

Not offered, and why:
- The rhasspy/piper program for macOS: its `piper_macos_aarch64` archive (release 2023.11.14-2) contains an x86_64 program. Piper voices run with sherpa-onnx instead.
- A whisper.cpp program: whisper.cpp publishes no macOS binaries. A whisper.cpp you installed yourself (for example `brew install whisper-cpp`) is found and used.
- Other Piper voices that were checked (lessac, ryan, hfc_female, amy, alan) carry non-commercial or "all rights reserved" dataset terms.
