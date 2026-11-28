# SPDX-License-Identifier: AGPL-3.0-only
# Simplified from Odysseus src/text_helpers.py (strip_think) and the tolerant JSON extraction used across its extractors.
"""Small text helpers shared by the workspace features."""
from __future__ import annotations
import json, re

_THINK = re.compile(r"<(think|thinking|thought)\b[^>]*>[\s\S]*?</\1>", re.I)
_OPEN = re.compile(r"<(think|thinking|thought)\b[^>]*>[\s\S]*$", re.I)
_TAG = re.compile(r"</?(think|thinking|thought)\b[^>]*>", re.I)


def strip_think(text: str, **_ignored) -> str:
    """Drop <think>…</think> reasoning blocks (closed or dangling) from model output."""
    if not text: return ""
    out = _THINK.sub("", text)
    out = _OPEN.sub("", out)
    return _TAG.sub("", out).strip()


def strip_fences(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"): t = t.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    return t


def extract_json_object(text: str) -> dict | None:
    """The first {...} in the text that parses as a JSON object (whole text first, then each '{' left to right)."""
    t = strip_fences(strip_think(text))
    try:
        d = json.loads(t)
        if isinstance(d, dict): return d
    except ValueError: pass
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", t):
        try:
            d, _ = dec.raw_decode(t[m.start():])
            if isinstance(d, dict): return d
        except ValueError: continue
    return None
