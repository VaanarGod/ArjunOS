# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus services/memory/memory_extractor.py extract_and_store(): flatten the recent window into one
# "analyze this transcript" message, ask for <=2 durable facts, keep only facts backed by an exact user quote,
# add the narrow regex fallbacks, de-duplicate, and store. Storage goes to the ArjunOS MemoryStore.
"""Automatic memory extraction."""
from __future__ import annotations
import logging
from ...security.redact import redact_text
from .memory_extract import (EXTRACT_SYSTEM_PROMPT, CONTEXT_WINDOW, _fallback_memory_candidates, _has_user_fact_evidence,
                             _is_text_duplicate, _parse_extraction_json, _USER_FACT_ASSERTION)

log = logging.getLogger(__name__)

# Odysseus categories -> ArjunOS memory categories. Preferences stay "proposed" until the user confirms them (ArjunOS rule).
CATEGORY_MAP = {"identity": "knowledge", "fact": "knowledge", "contact": "knowledge", "goal": "knowledge",
                "project": "project", "preference": "preference"}


def worth_asking(messages: list[dict]) -> bool:
    """Cheap gate before spending a model call: some user turn in the window states something about themselves."""
    return any(m.get("role") == "user" and _USER_FACT_ASSERTION.search(m.get("content") or "") for m in messages)


def transcript_messages(messages: list[dict]) -> list:
    flat = "\n\n".join(f"{m.get('role', '?')}: {m.get('content', '')}" for m in messages)
    return [{"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
            {"role": "user", "content": "Conversation to analyze:\n\n" + flat + "\n\nReturn the JSON array of durable facts now (or [] if none)."}]


async def extract_and_store(memory, llm, messages: list[dict], *, project: str | None = None) -> list:
    """messages: plain {"role","content"} dicts (text only). llm: async (list[dict]) -> str. Returns the memories added."""
    recent = [m for m in messages if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)][-CONTEXT_WINDOW:]
    if len(recent) < 2 or not worth_asking(recent): return []
    facts: list = []
    try:
        facts = _parse_extraction_json(await llm(transcript_messages(recent)))
    except Exception as e:                                       # a failed model call must never break the chat
        log.warning("memory extraction call failed: %s", e)
    facts = [f for f in facts if isinstance(f, dict) and _has_user_fact_evidence(f, recent)]
    facts += _fallback_memory_candidates(recent)
    existing = [{"text": m.content} for m in memory.list(limit=500)]
    added = []
    for f in facts[:4]:
        text = str(f.get("text") or "").strip()
        if len(text) < 5 or len(text) > 300: continue
        if redact_text(text) != text: continue                  # never auto-save anything that looks like a secret
        if _is_text_duplicate(text, existing): continue
        cat = CATEGORY_MAP.get(str(f.get("category") or "fact").lower(), "knowledge")
        mem = memory.add(text, category=cat, source="agent", project=project,
                         provenance={"via": "auto-memory", "evidence": str(f.get("evidence") or "")[:300]})
        existing.append({"text": text}); added.append(mem)
    return added
