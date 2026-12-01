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
# Whisper sizes for whisper.cpp (official ggml files, sizes and SHA-256 from the Hugging Face repo's LFS pointers). The id is the
# file's middle part (ggml-<id>.bin) and the value of the voice_whisper_model setting.
WHISPER_GGML = {
    "base.en": ("base (English)", 147_964_211, "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002", "Fast, good accuracy."),
    "small.en": ("small (English)", 487_614_201, "c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d", "More accurate than base, still quick."),
    "medium.en": ("medium (English)", 1_533_774_781, "cc37e93478338ec7700281a7ac30a10128929eb8f427dda2e865faa8f6da4356", "Very accurate English; slower, needs about 2 GB of memory."),
    "large-v3-turbo": ("large v3 turbo (many languages)", 1_624_555_275, "1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69", "Close to large v3 accuracy at several times the speed; recognises the spoken language."),
    "large-v3": ("large v3 (many languages)", 3_095_033_483, "64d182b440b98d5203c4f9bd541544d84c605196c4f7b845dfa11fb23594d1e2", "The most accurate and the slowest; needs about 4 GB of memory."),
}

VOICE = [
    # Pinned to 1.13.8, the last release with espeak-ng built in: 2.x ignores --vits-data-dir, so Piper voices fail to turn text into sound.
    Item("tool.sherpa-onnx", "archive", "sherpa-onnx speech runtime", "speech_runtime", "Apache-2.0", 20_314_448,
         url=GH_SHERPA + "v1.13.8/sherpa-onnx-v1.13.8-osx-arm64-shared.tar.bz2",
         sha256="b10e5c7e2c30ea03de9c442655d14860d9edc475c6251d58a8f5f06e913a1d56", dest="tools/sherpa-onnx",
         homepage="https://github.com/k2-fsa/sherpa-onnx", note="The program that runs speech models on this Mac (Apple Silicon build). Needed by Whisper, Parakeet and Piper below."),
    Item("stt.whisper-base.en", "archive", "Whisper base (English), for sherpa-onnx", "speech_input", "MIT (OpenAI Whisper)", 208_576_005, exact_size=True,
         url=GH_SHERPA + "asr-models/sherpa-onnx-whisper-base.en.tar.bz2", dest="stt/whisper-base.en",
         homepage="https://github.com/openai/whisper", note="Speech-to-text for push-to-talk. Good accuracy, fast on Apple Silicon."),
    *[Item(f"stt.whisper-ggml-{wid}", "file", f"Whisper {title}, for whisper.cpp", "speech_input", "MIT (OpenAI Whisper)", size,
           url=f"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{wid}.bin", sha256=sha, dest=f"stt/ggml-{wid}.bin",
           homepage="https://github.com/ggml-org/whisper.cpp", note=f"{note} Runs with the whisper.cpp program already on this Mac (for example Homebrew's whisper-cli).")
      for wid, (title, size, sha, note) in WHISPER_GGML.items()],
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
    Item("tts.kokoro-multi-lang-v1_0", "archive", "Kokoro voices (54 voices, 9 languages)", "speech_output", "Apache-2.0 (hexgrad Kokoro-82M)", 132_353_410,
         url=GH_SHERPA + "tts-models/kokoro-int8-multi-lang-v1_0.tar.bz2",
         sha256="72c347230107ef8a31098ec4d468a605244beef5f1ed00db97efa13518800653", dest="tts/kokoro-multi-lang-v1_0",
         homepage="https://huggingface.co/hexgrad/Kokoro-82M",
         note="Kokoro, a small and very natural voice model, run by sherpa-onnx on this Mac (8-bit). All 54 voices come in this one package; pick the ones you want in Settings → Voice."),
    # The same voices at full precision: larger, but about 1.6x faster on Apple Silicon (8-bit maths is slow on ARM CPUs). Measured on an M1:
    # a 4.8 s sentence took 2.8 s instead of 4.4 s. Used instead of the 8-bit package once installed.
    Item("tts.kokoro-multi-lang-v1_0-full", "archive", "Kokoro voices, full model (faster)", "speech_output", "Apache-2.0 (hexgrad Kokoro-82M)", 349_886_476,
         url=GH_SHERPA + "tts-models/kokoro-multi-lang-v1_0.tar.bz2",
         sha256="60703707bc05ccd48d60e1eb723f38b07d6e474795a0b6a588d7220400e0f7a4", dest="tts/kokoro-multi-lang-v1_0-full",
         homepage="https://huggingface.co/hexgrad/Kokoro-82M",
         note="The same Kokoro voices (Jarvis included) at full precision: a bigger download that speaks about 1.6 times faster on Apple Silicon, so replies start sooner."),
]

CATALOG = [*EMBEDDINGS, *VISION, *VOICE]
