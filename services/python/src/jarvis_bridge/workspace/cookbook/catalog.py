# SPDX-License-Identifier: AGPL-3.0-only
# The family list is Odysseus routes/cookbook_routes.py _OLLAMA_FALLBACK_LIBRARY (copied; llama3.2's 11b/90b tags live
# under llama3.2-vision in Ollama, so they moved there, and embedding models are left out of chat recommendations).
# Context lengths, MoE sizes and licenses are ArjunOS additions so hwfit can score each tag and the downloader can show it.
"""Ollama models the cookbook can recommend, one row per pullable tag, in the shape services/hwfit expects."""
from __future__ import annotations
import re

OLLAMA_LIBRARY = [
    {"name": "qwen2.5", "description": "Qwen2.5 series — strong general/coding model from Alibaba.", "sizes": ["0.5b", "1.5b", "3b", "7b", "14b", "32b", "72b"]},
    {"name": "qwen2.5-coder", "description": "Code-specialized Qwen2.5 family.", "sizes": ["0.5b", "1.5b", "3b", "7b", "14b", "32b"]},
    {"name": "qwen3", "description": "Qwen3 — newer Alibaba family with hybrid reasoning.", "sizes": ["0.6b", "1.7b", "4b", "8b", "14b", "32b"]},
    {"name": "llama3.2", "description": "Meta Llama 3.2 instruct (tiny variants).", "sizes": ["1b", "3b"]},
    {"name": "llama3.2-vision", "description": "Meta Llama 3.2 Vision instruct.", "sizes": ["11b", "90b"]},
    {"name": "llama3.1", "description": "Meta Llama 3.1 instruct.", "sizes": ["8b", "70b", "405b"]},
    {"name": "llama3.3", "description": "Meta Llama 3.3 70B instruct.", "sizes": ["70b"]},
    {"name": "gemma3", "description": "Google Gemma 3 — multimodal capable open-weights.", "sizes": ["1b", "4b", "12b", "27b"]},
    {"name": "gemma2", "description": "Google Gemma 2 instruct.", "sizes": ["2b", "9b", "27b"]},
    {"name": "mistral", "description": "Mistral 7B instruct — small, fast generalist.", "sizes": ["7b"]},
    {"name": "mistral-nemo", "description": "Mistral NeMo 12B instruct.", "sizes": ["12b"]},
    {"name": "mistral-small", "description": "Mistral Small 22B / 24B instruct.", "sizes": ["22b", "24b"]},
    {"name": "mixtral", "description": "Mistral MoE 8x7B / 8x22B.", "sizes": ["8x7b", "8x22b"]},
    {"name": "phi3", "description": "Microsoft Phi-3 small / medium.", "sizes": ["mini", "medium"]},
    {"name": "phi4", "description": "Microsoft Phi-4 14B.", "sizes": ["14b"]},
    {"name": "deepseek-r1", "description": "DeepSeek R1 reasoning model (distilled variants).", "sizes": ["1.5b", "7b", "8b", "14b", "32b", "70b"]},
    {"name": "deepseek-v3", "description": "DeepSeek V3 MoE 671B (huge — needs serious VRAM).", "sizes": ["671b"]},
    {"name": "codellama", "description": "Meta Code Llama instruct family.", "sizes": ["7b", "13b", "34b", "70b"]},
    {"name": "starcoder2", "description": "BigCode StarCoder2 — code completion.", "sizes": ["3b", "7b", "15b"]},
    {"name": "deepseek-coder-v2", "description": "DeepSeek Coder V2 — code MoE.", "sizes": ["16b", "236b"]},
    {"name": "llava", "description": "LLaVA multimodal vision-language model.", "sizes": ["7b", "13b", "34b"]},
    {"name": "minicpm-v", "description": "MiniCPM-V multimodal.", "sizes": ["8b"]},
    {"name": "command-r", "description": "Cohere Command R — RAG-oriented.", "sizes": ["35b"]},
    {"name": "command-r-plus", "description": "Cohere Command R+ — larger RAG model.", "sizes": ["104b"]},
    {"name": "qwq", "description": "Qwen QwQ reasoning preview.", "sizes": ["32b"]},
    {"name": "smollm2", "description": "HuggingFaceTB SmolLM2 — tiny capable models.", "sizes": ["135m", "360m", "1.7b"]},
    {"name": "granite3.1-dense", "description": "IBM Granite 3.1 dense instruct.", "sizes": ["2b", "8b"]},
    {"name": "nemotron", "description": "NVIDIA Nemotron 70B.", "sizes": ["70b"]},
    {"name": "olmo2", "description": "AI2 OLMo 2 open-weights.", "sizes": ["7b", "13b"]},
]

# family -> (provider, context window Ollama serves, license, use_case hint)
FAMILY = {
    "qwen2.5": ("Alibaba", 32768, "Apache-2.0", "chat"), "qwen2.5-coder": ("Alibaba", 32768, "Apache-2.0", "coding"),
    "qwen3": ("Alibaba", 40960, "Apache-2.0", "reasoning"), "llama3.2": ("Meta", 131072, "Llama 3.2 Community License", "chat"),
    "llama3.2-vision": ("Meta", 131072, "Llama 3.2 Community License", "multimodal"), "llama3.1": ("Meta", 131072, "Llama 3.1 Community License", "chat"),
    "llama3.3": ("Meta", 131072, "Llama 3.3 Community License", "chat"), "gemma3": ("Google", 131072, "Gemma Terms of Use", "multimodal"),
    "gemma2": ("Google", 8192, "Gemma Terms of Use", "chat"), "mistral": ("Mistral AI", 32768, "Apache-2.0", "chat"),
    "mistral-nemo": ("Mistral AI", 131072, "Apache-2.0", "chat"), "mistral-small": ("Mistral AI", 32768, "Apache-2.0", "chat"),
    "mixtral": ("Mistral AI", 32768, "Apache-2.0", "chat"), "phi3": ("Microsoft", 4096, "MIT", "chat"), "phi4": ("Microsoft", 16384, "MIT", "reasoning"),
    "deepseek-r1": ("DeepSeek", 131072, "MIT", "reasoning"), "deepseek-v3": ("DeepSeek", 163840, "DeepSeek Model License", "chat"),
    "codellama": ("Meta", 16384, "Llama 2 Community License", "coding"), "starcoder2": ("BigCode", 16384, "BigCode OpenRAIL-M", "coding"),
    "deepseek-coder-v2": ("DeepSeek", 163840, "DeepSeek Model License", "coding"), "llava": ("LLaVA", 4096, "Llama 2 Community License (LLaVA)", "multimodal"),
    "minicpm-v": ("OpenBMB", 32768, "MiniCPM Model License", "multimodal"), "command-r": ("Cohere", 131072, "CC-BY-NC-4.0 (non-commercial)", "chat"),
    "command-r-plus": ("Cohere", 131072, "CC-BY-NC-4.0 (non-commercial)", "chat"), "qwq": ("Alibaba", 40960, "Apache-2.0", "reasoning"),
    "smollm2": ("Hugging Face", 8192, "Apache-2.0", "chat"), "granite3.1-dense": ("IBM", 131072, "Apache-2.0", "chat"),
    "nemotron": ("NVIDIA", 131072, "Llama 3.1 Community License", "chat"), "olmo2": ("Ai2", 4096, "Apache-2.0", "chat"),
}
# tags whose license differs from the rest of the family
LICENSE_OVERRIDE = {"qwen2.5:3b": "Qwen Research License (non-commercial)", "qwen2.5:72b": "Qwen License",
                    "qwen2.5-coder:3b": "Qwen Research License (non-commercial)", "mistral-small:22b": "Mistral Research License (non-commercial)",
                    "gemma3:1b": "Gemma Terms of Use"}
CONTEXT_OVERRIDE = {"gemma3:1b": 32768, "mixtral:8x22b": 65536}
NAMED_SIZES = {"phi3:mini": 3.8, "phi3:medium": 14.0}
# MoE tags: (total params B, active params B)
MOE = {"mixtral:8x7b": (46.7, 12.9), "mixtral:8x22b": (141.0, 39.0), "deepseek-v3:671b": (671.0, 37.0),
       "deepseek-coder-v2:16b": (15.7, 2.4), "deepseek-coder-v2:236b": (236.0, 21.0)}
OLLAMA_QUANT = "Q4_K_M"        # what Ollama pulls for a bare size tag


def _size_b(tag: str, size: str) -> float:
    if tag in MOE: return MOE[tag][0]
    if tag in NAMED_SIZES: return NAMED_SIZES[tag]
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([bm])", size)
    if not m: return 0.0
    v = float(m.group(1)); return v / 1000 if m.group(2) == "m" else v


def hwfit_rows() -> list[dict]:
    rows = []
    for fam in OLLAMA_LIBRARY:
        provider, ctx, lic, uc = FAMILY[fam["name"]]
        for size in fam["sizes"]:
            tag = f"{fam['name']}:{size}"
            pb = _size_b(tag, size)
            if pb <= 0: continue
            row = {"name": tag, "provider": provider, "parameter_count": f"{pb:g}B", "parameters_raw": int(pb * 1e9),
                   "context_length": CONTEXT_OVERRIDE.get(tag, ctx), "use_case": uc, "quantization": OLLAMA_QUANT, "is_gguf": True,
                   "format": "gguf", "description": fam["description"], "license": LICENSE_OVERRIDE.get(tag, lic),
                   "homepage": f"https://ollama.com/library/{fam['name']}"}
            if tag in MOE: row.update(is_moe=True, active_parameters=int(MOE[tag][1] * 1e9))
            rows.append(row)
    return rows


def by_name() -> dict:
    return {r["name"]: r for r in hwfit_rows()}
