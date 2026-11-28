# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""Deterministic PII backstop behind the model.

Ported from Sentient OS `Engine/PIIScan.swift`. A small local model can slip, so any would-be survivor whose summary or title contains a US SSN,
a Luhn-valid card number or a passport number is dropped whole as 'sensitive'. Tuned to prefer dropping a good summary over leaking one identifier.
"""
from __future__ import annotations
import re

# 3-2-4 digits with a separator; invalid ranges skipped (area 000/666/9xx, group 00, serial 0000). Separators required: a bare 9-digit run is too noisy.
_SSN = re.compile(r"\b(?!000|666|9\d\d)\d{3}[ -](?!00)\d{2}[ -](?!0000)\d{4}\b")
_CARD = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")                       # 13-19 digits, then Luhn
_PASSPORT = re.compile(r"(?i)passport\b.{0,24}?\b(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{6,9}\b")   # context-gated: needs the word 'passport' nearby


def luhn_valid(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        if not ch.isdigit(): return False
        d = int(ch)
        v = (d * 2 - 9 if d * 2 > 9 else d * 2) if alt else d
        total += v; alt = not alt
    return total % 10 == 0


def contains_card_number(text: str) -> bool:
    for m in _CARD.finditer(text):
        digits = "".join(c for c in m.group(0) if c.isdigit())
        if 13 <= len(digits) <= 19 and luhn_valid(digits): return True
    return False


def contains_high_risk_pii(text: str) -> bool:
    if not text: return False
    return bool(_SSN.search(text)) or contains_card_number(text) or bool(_PASSPORT.search(text))
