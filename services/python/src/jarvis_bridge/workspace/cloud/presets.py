# SPDX-License-Identifier: AGPL-3.0-only
# Follows Odysseus routes/webhook/webhook_routes.py (KNOWN_PROVIDERS) and src/llm_core.py
# (_detect_provider, _provider_label, _normalize_anthropic_url): the known hosted providers,
# their OpenAI-compatible base URLs, and the Anthropic exception.
"""Hosted model providers the user can switch on with an API key."""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    base_url: str          # includes the API version prefix (".../v1")
    kind: str = "openai"   # "openai" (OpenAI-compatible) | "anthropic" (Messages API)
    key_url: str = ""      # where the user gets a key
    key_prefix: str = ""   # typical key prefix, used only for a friendly hint


PRESETS: dict[str, Preset] = {p.id: p for p in [
    Preset("openai", "OpenAI", "https://api.openai.com/v1", key_url="https://platform.openai.com/api-keys", key_prefix="sk-"),
    Preset("anthropic", "Anthropic", "https://api.anthropic.com/v1", kind="anthropic", key_url="https://console.anthropic.com/settings/keys", key_prefix="sk-ant-"),
    Preset("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", key_url="https://openrouter.ai/keys", key_prefix="sk-or-"),
    Preset("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", key_url="https://aistudio.google.com/apikey"),
    Preset("groq", "Groq", "https://api.groq.com/openai/v1", key_url="https://console.groq.com/keys", key_prefix="gsk_"),
    Preset("mistral", "Mistral", "https://api.mistral.ai/v1", key_url="https://console.mistral.ai/api-keys"),
    Preset("deepseek", "DeepSeek", "https://api.deepseek.com/v1", key_url="https://platform.deepseek.com/api_keys", key_prefix="sk-"),
    Preset("together", "Together AI", "https://api.together.xyz/v1", key_url="https://api.together.ai/settings/api-keys"),
    Preset("fireworks", "Fireworks", "https://api.fireworks.ai/inference/v1", key_url="https://fireworks.ai/account/api-keys"),
    Preset("cerebras", "Cerebras", "https://api.cerebras.ai/v1", key_url="https://cloud.cerebras.ai"),
    Preset("xai", "xAI", "https://api.x.ai/v1", key_url="https://console.x.ai"),
]}

KEY_PREFIX = "cloud:"


def endpoint_key(preset_id: str) -> str:
    return KEY_PREFIX + preset_id


def is_cloud_key(key: str) -> bool:
    return isinstance(key, str) and key.startswith(KEY_PREFIX)


def preset_for_key(key: str) -> Preset | None:
    return PRESETS.get(key[len(KEY_PREFIX):]) if is_cloud_key(key) else None
