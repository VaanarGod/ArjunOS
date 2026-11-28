"""Everything ArjunOS can offer to download, with its license and size. Each feature adds the items it needs here.
Sizes of Ollama models are what the Ollama library lists (Ollama verifies every layer's SHA-256 itself while pulling)."""
from __future__ import annotations
from .manager import Item

MB, GB = 1_000_000, 1_000_000_000

EMBEDDINGS = [
    Item("ollama.nomic-embed-text", "ollama", "Nomic Embed Text", "embeddings", "Apache-2.0", 274 * MB, model="nomic-embed-text",
         homepage="https://ollama.com/library/nomic-embed-text",
         note="A small embedding model for semantic search over your memories and notes. Runs in Ollama on this Mac."),
]

VISION = [
    Item("ollama.qwen2.5vl-7b", "ollama", "Qwen2.5-VL 7B", "vision", "Apache-2.0", 6_000 * MB, model="qwen2.5vl:7b", min_ram_gb=16,
         homepage="https://ollama.com/library/qwen2.5vl", note="A vision model that reads scanned pages and photos of documents. Runs in Ollama on this Mac."),
    Item("ollama.qwen2.5vl-3b", "ollama", "Qwen2.5-VL 3B", "vision", "Qwen Research License (non-commercial use)", 3_200 * MB, model="qwen2.5vl:3b", min_ram_gb=8,
         homepage="https://ollama.com/library/qwen2.5vl", note="A small vision model that reads scanned pages. Its license allows non-commercial use only."),
    Item("ollama.llama3.2-vision-11b", "ollama", "Llama 3.2 Vision 11B", "vision", "Llama 3.2 Community License", 7_800 * MB, model="llama3.2-vision:11b", min_ram_gb=24,
         homepage="https://ollama.com/library/llama3.2-vision", note="A larger vision model from Meta. Runs in Ollama on this Mac."),
]


def recommend_vision(free_bytes: int | None, total_bytes: int | None = None) -> str:
    """The vision model to offer: the strongest one that fits in the memory that is free now (with room to spare), else the smallest."""
    free = (free_bytes or 0) / GB
    total = (total_bytes or 0) / GB
    if free >= 9 and total >= 16: return "ollama.qwen2.5vl-7b"
    return "ollama.qwen2.5vl-3b"


HF_PARAKEET = "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/resolve/main/"
GH_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"

# Voice. whisper.cpp and Piper do not publish working Apple Silicon programs (whisper.cpp's releases carry no macOS binary; Piper's
# "macos_aarch64" archive holds an x86_64 program), so speech runs on sherpa-onnx (k2-fsa, Apache-2.0): one small program that runs
# Whisper, NVIDIA Parakeet and Piper voices on this Mac. A whisper.cpp program the user already has (e.g. Homebrew's whisper-cli) is used
# with the official ggml model instead.
VOICE = [
    Item("tool.sherpa-onnx", "archive", "sherpa-onnx speech runtime", "speech_runtime", "Apache-2.0", 21_914_267,
         url=GH_SHERPA + "v2.0.3/sherpa-onnx-v2.0.3-osx-arm64-shared.tar.bz2",
         sha256="14afb4ed15dc4f376c69be5a795039824e47f5ffcfc2488556f796ecaf420d07", dest="tools/sherpa-onnx",
         homepage="https://github.com/k2-fsa/sherpa-onnx", note="The program that runs speech models on this Mac (Apple Silicon build). Needed by Whisper, Parakeet and Piper below."),
    Item("stt.whisper-base.en", "archive", "Whisper base (English), for sherpa-onnx", "speech_input", "MIT (OpenAI Whisper)", 208_576_005, exact_size=True,
         url=GH_SHERPA + "asr-models/sherpa-onnx-whisper-base.en.tar.bz2", dest="stt/whisper-base.en",
         homepage="https://github.com/openai/whisper", note="Speech-to-text for push-to-talk. Good accuracy, fast on Apple Silicon."),
    Item("stt.whisper-ggml-base.en", "file", "Whisper base (English), for whisper.cpp", "speech_input", "MIT (OpenAI Whisper)", 147_964_211,
         url="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin",
         sha256="a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002", dest="stt/ggml-base.en.bin",
         homepage="https://github.com/ggml-org/whisper.cpp", note="The model file for a whisper.cpp program already installed on this Mac (for example Homebrew's whisper-cli)."),
    Item("stt.parakeet-tdt-0.6b-v2", "files", "NVIDIA Parakeet TDT 0.6B v2 (English)", "speech_input", "CC-BY-4.0 (NVIDIA)", 661_288_526,
         dest="stt/parakeet-tdt-0.6b-v2-int8", homepage="https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2",
         note="A second speech-to-text engine from NVIDIA's NeMo family, run by sherpa-onnx (8-bit). Very accurate English with punctuation.",
         files=((HF_PARAKEET + "encoder.int8.onnx", "encoder.int8.onnx", "92a10bd9c23936ea0566c29f963bc57c2a5df4261b6a8921c39abea66557ca8b", 652_282_309),
                (HF_PARAKEET + "decoder.int8.onnx", "decoder.int8.onnx", "4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41", 7_257_753),
                (HF_PARAKEET + "joiner.int8.onnx", "joiner.int8.onnx", "77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428", 1_739_080),
                (HF_PARAKEET + "tokens.txt", "tokens.txt", "", 9_384))),
    Item("tts.piper-libritts_r-medium", "archive", "Piper voice: LibriTTS-R (US English)", "speech_output", "CC-BY-4.0 (LibriTTS-R dataset)", 82_038_311,
         url=GH_SHERPA + "tts-models/vits-piper-en_US-libritts_r-medium.tar.bz2",
         sha256="10dc268f3e371696d721486123e2705a9fc1faa113491979fde4d88dba1f1b1c", dest="tts/piper-libritts_r-medium",
         homepage="https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/libritts_r/medium",
         note="A natural Piper voice for spoken replies, run by sherpa-onnx on this Mac."),
]

CATALOG = [*EMBEDDINGS, *VISION, *VOICE]
