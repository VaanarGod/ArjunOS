# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus services/memory/memory_extractor.py (prompts, fallback candidates, evidence check,
# duplicate detection and tolerant JSON parsing are copied; storage is adapted to the ArjunOS MemoryStore).
"""Automatic memory: after a chat turn, pull out at most two durable facts the USER stated about themselves."""

import hashlib
import json
import logging
import os
import re
import time
from typing import Optional

logger = logging.getLogger(__name__)
def _tidy_state_path(memory_manager) -> str:
    """Sidecar JSON next to memory.json that remembers the fingerprint of
    the last successfully-audited state per owner. Lets the audit short-
    circuit when nothing has changed since the previous tidy — running
    the LLM again on an already-clean list was wasting 30-120s per call
    and occasionally timing out on the second pass."""
    return os.path.join(os.path.dirname(memory_manager.memory_file), "memory_tidy_state.json")


def _fingerprint_entries(entries) -> str:
    """Stable hash of an owner's memories — order-independent, depends
    only on id+text+category. Any add/edit/delete invalidates it."""
    items = sorted(
        (str(e.get("id", "")), e.get("text", ""), e.get("category", ""))
        for e in _memory_dicts(entries)
    )
    h = hashlib.sha256()
    for triple in items:
        h.update(("\x1f".join(triple) + "\x1e").encode("utf-8"))
    return h.hexdigest()


def _memory_dicts(entries):
    for entry in entries or []:
        if isinstance(entry, dict):
            yield entry


def _load_tidy_state(memory_manager) -> dict:
    path = _tidy_state_path(memory_manager)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_tidy_state(memory_manager, owner: Optional[str], fingerprint: str) -> None:
    path = _tidy_state_path(memory_manager)
    state = _load_tidy_state(memory_manager)
    state[owner or ""] = {"fingerprint": fingerprint}
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except OSError as e:
        logger.warning(f"Could not persist tidy fingerprint: {e}")

EXTRACT_SYSTEM_PROMPT = (
    "You are a memory extraction assistant. Analyze the conversation and extract ONLY "
    "durable personal facts about the user that would be useful across many future conversations.\n\n"
    "Good examples: name, job title, city, family members, long-term projects, strong preferences.\n"
    "Bad examples: what they asked about today, temporary moods, generic statements, "
    "things the assistant said, one-off tasks, opinions on the current topic.\n\n"
    "Rules:\n"
    "- MAX 2 facts per conversation — only the most important\n"
    "- Only extract facts the USER explicitly stated about themselves\n"
    "- Questions, requests to inspect records, and tool/assistant output are not evidence\n"
    "- Each fact must be a single short sentence (under 15 words)\n"
    "- If a fact is similar to something likely already known, skip it\n"
    "- If nothing durable was revealed, return []\n\n"
    "Return a JSON array of objects with 'text', 'category', and 'evidence' fields. "
    "Evidence must be an exact quote from a user's own factual statement.\n"
    "Categories: 'identity', 'preference', 'fact', 'contact', 'project', 'goal'\n\n"
    "Return ONLY valid JSON, no markdown fences."
)

# How many recent messages to include for extraction
CONTEXT_WINDOW = 6

PERSONA_MEMORY_SYSTEM_PROMPT = (
    "You maintain concise continuity notes for one active chat persona. "
    "Update the existing notes using only durable details established in the transcript. "
    "Keep details that help the same persona stay consistent in future conversations: "
    "relationship context, names, preferences, recurring story details, boundaries, and unresolved threads. "
    "Do not store generic chat events, temporary wording, assistant reasoning, or one-off requests. "
    "Never invent details. Return only the updated notes as short bullet points, max 12 bullets. "
    "If there is nothing worth keeping, return the existing notes unchanged or an empty string."
)

HEALTH_PERSONA_MEMORY_SYSTEM_PROMPT = (
    "You maintain a cautious health-record brief for a medical reasoning persona. "
    "Update the existing brief using only medically durable information from the transcript. "
    "Keep facts that may matter in future health conversations: confirmed diagnoses, chronic conditions, "
    "surgeries/procedures, allergies, regular medications/supplements, important test results, clinicians/hospitals, "
    "ongoing symptoms or care plans, and the user's preferences for medical explanations. "
    "Use uncertainty labels when needed: 'reported', 'possible', 'asked about', 'unclear'. "
    "Do not turn guesses into diagnoses. Do not store casual one-off symptoms unless they are recurring, severe, "
    "or tied to an ongoing episode. Never invent facts. Return only the updated brief with these headings when useful: "
    "Medical profile, Medications/allergies, Episodes/open questions, Preferences. Max 16 concise bullets total. "
    "If nothing medically durable changed, return the existing brief unchanged or an empty string."
)

AUDIT_SYSTEM_PROMPT = (
    "You are a memory database curator. Be CONSERVATIVE: remove only TRUE "
    "duplicates and clearly useless entries. Every distinct fact must survive. "
    "When in doubt, KEEP the entry. Return the cleaned list.\n\n"
    "Rules:\n"
    "1. MERGE only entries that state the SAME fact in different words. If you "
    "are not sure two entries are the same fact, KEEP BOTH.\n"
    "   Merge: 'User's name is Sam' + 'The user is called Sam' -> one.\n"
    "   Do NOT merge related-but-distinct facts: 'Likes Python' and 'Uses "
    "Python at work' are DIFFERENT — keep both.\n"
    "2. REMOVE only entries that are genuinely worthless: about what the AI did "
    "(not the user), empty, or meaningless. Do NOT drop a real fact just "
    "because it seems minor or niche.\n"
    "3. Keep the original wording. Only lightly trim obvious redundancy — do "
    "NOT aggressively rewrite or shorten.\n"
    "4. Preserve the 'id' of the entry you keep when merging.\n"
    "5. Never invent facts. When unsure, KEEP.\n\n"
    "Return a JSON array of objects with fields: id, text, category.\n"
    "Return ONLY valid JSON, no markdown fences."
)

AUDIT_INTERVAL = 5  # audit every N new memories added
AUTO_PINNED_IDENTITY_LIMIT = 5


def _is_owner_memory(entry, owner):
    if owner:
        return entry.get("owner") == owner or entry.get("owner") is None
    return True


def _is_auto_pinned_identity(entry):
    return (
        bool(entry.get("pinned"))
        and (entry.get("category") or "").lower() in {"identity", "contact"}
    )
_extractions_since_audit = 0


def _message_text(message) -> str:
    content = getattr(message, "content", None)
    if content is None and isinstance(message, dict):
        content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            else:
                parts.append(str(item))
        return " ".join(p for p in parts if p).strip()
    return ""


def _message_role(message) -> str:
    role = getattr(message, "role", None)
    if role is None and isinstance(message, dict):
        role = message.get("role")
    return str(role or "").lower()


def _clean_memory_value(value: str, max_len: int = 80) -> str:
    value = re.sub(r"\s+", " ", value or "").strip(" .,!?:;\"'`“”‘’")
    value = re.sub(r"^(?:the|a|an)\s+", "", value, flags=re.I)
    if not value or len(value) > max_len:
        return ""
    if re.search(r"https?://|@|[{}<>]", value):
        return ""
    return value


def _fallback_memory_candidates(messages) -> list[dict]:
    """Extract obvious durable facts without relying on the LLM.

    This is deliberately narrow. The LLM remains the main extractor, but
    simple identity/preference/goal statements should not silently vanish just
    because the background model judged them too conversational.
    """
    candidates = []
    seen = set()

    def add(text: str, category: str):
        text = _clean_memory_value(text, 120)
        if not text:
            return
        key = text.lower()
        if key in seen:
            return
        seen.add(key)
        candidates.append({"text": text, "category": category})

    for msg in messages:
        if _message_role(msg) != "user":
            continue
        text = _message_text(msg)
        if not text:
            continue

        m = re.search(
            r"\bmy name is\s+([A-Za-z][A-Za-z0-9 '\-]{0,49}?)"
            r"(?=\s+(?:and|but|please)\b|[.!?;,\n]|$)", text, re.I,
        )
        if m:
            name = _clean_memory_value(m.group(1), 50)
            if name:
                add(f"User's name is {name}.", "identity")

        m = re.search(r"\bcall me\s+([A-Za-z][A-Za-z0-9 .'\-]{1,50})\b", text, re.I)
        if m:
            name = _clean_memory_value(m.group(1), 50)
            if name:
                add(f"User wants to be called {name}.", "identity")

        m = re.search(r"\bi (?:live in|am from|'m from)\s+([^.!?\n]{2,80})", text, re.I)
        if m:
            place = _clean_memory_value(m.group(1), 80)
            if place:
                add(f"User lives in {place}.", "identity")

        m = re.search(r"\bi (prefer|like|love|hate|do not like|don't like)\s+([^.!?\n]{4,100})", text, re.I)
        if m:
            preference = _clean_memory_value(m.group(2), 100)
            if preference:
                # The same pattern catches likes and dislikes; keep the stored
                # sentiment faithful instead of recording every match as a
                # preference ("I hate cilantro" must not become "User prefers
                # cilantro").
                verb = m.group(1).lower()
                if verb in ("hate", "do not like", "don't like"):
                    add(f"User dislikes {preference}.", "preference")
                else:
                    add(f"User prefers {preference}.", "preference")

        m = re.search(
            r"\bi (?:(?:want|would like|plan|hope) to|wanna) "
            r"(?:go|travel|move|visit) to\s+([^.!?\n]{2,80})",
            text,
            re.I,
        )
        if m:
            destination = _clean_memory_value(m.group(1), 80)
            if destination:
                add(f"User wants to visit {destination}.", "goal")

    return candidates[:2]


_USER_FACT_ASSERTION = re.compile(
    r"\b(?:i(?:'m| am| live| work| use| have| prefer| like| love| hate| own| study| grew up)\b"
    r"|my\s+[a-z][a-z -]{0,40}\s+(?:is|are|was|works|lives)\b"
    r"|we\s+(?:are|live|work|have|own)\b"
    r"|our\s+[a-z][a-z -]{0,40}\s+(?:is|are|was)\b)",
    re.IGNORECASE,
)


def _has_user_fact_evidence(fact: dict, messages) -> bool:
    """Require an exact user assertion before persisting an LLM-inferred memory."""
    evidence = fact.get("evidence")
    if not isinstance(evidence, str):
        return False
    evidence = re.sub(r"\s+", " ", evidence).strip()
    if len(evidence.split()) < 3 or not _USER_FACT_ASSERTION.match(evidence):
        return False
    for message in messages:
        if _message_role(message) != "user":
            continue
        utterance = re.sub(r"\s+", " ", _message_text(message)).strip()
        position = utterance.casefold().find(evidence.casefold())
        if position < 0:
            continue
        # Judge the clause containing the quote, so a later question does not
        # erase an earlier factual statement in the same user turn.
        clause_start = max(
            utterance.rfind(mark, 0, position) for mark in (".", "?", "!", ";")
        ) + 1
        clause_end = min(
            [end for mark in (".", "?", "!", ";")
             if (end := utterance.find(mark, position)) >= 0] or [len(utterance)]
        )
        clause = utterance[clause_start:clause_end].strip()
        # A question about one's records is not a statement of the answer.
        if utterance[clause_end:clause_end + 1] == "?" or re.match(
            r"^(?:who|what|where|when|why|how|do|does|did|can|could|would|"
            r"show|list|find|search|tell|summarize|open|read)\b",
            clause, re.IGNORECASE,
        ):
            continue
        return True
    return False


_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Function words carry no distinguishing content. Dropping them before
# comparing two facts keeps punctuation and harmless rephrasing from defeating
# the duplicate check.
_STOPWORDS = frozenset(
    "a an the and or but if then of to in on at for with by from as is are was "
    "were be been being do does did has have had it its this that these those "
    "there here user users someone somebody they them their he she his her him i "
    "we you your my our me us who whom whose what when where why how also "
    "currently now still about into over under again more most very can could "
    "may might must will would should".split()
)

# Words that frame a name/username statement; excluded when reading the value
# so the actual name tokens can be compared.
_NAME_TEMPLATE_WORDS = frozenset(
    "name names named called call appears appear seems seem the user users his "
    "her their it is are was were be been being username usernames login "
    "account handle".split()
)

_NAME_KEYWORDS = frozenset({"name", "named", "called"})
_USERNAME_KEYWORDS = frozenset({"username", "login"})


def _content_tokens(text: str) -> set:
    """Lowercased content tokens with punctuation and stopwords removed."""
    toks = _TOKEN_RE.findall((text or "").lower())
    return {t for t in toks if t not in _STOPWORDS and len(t) >= 2}


def _name_slot(text: str):
    """Return (slot, value_tokens) when text states a name/username, else None.

    Tokens are scanned so "username" is never mistaken for "name", and the
    first keyword decides the slot (a sentence about a server *named* X that
    also mentions a *username* Y is a 'name' fact, not a username fact)."""
    words = _TOKEN_RE.findall((text or "").lower())
    slot = None
    for w in words:
        if w in _NAME_KEYWORDS:
            slot = "name"
            break
        if w in _USERNAME_KEYWORDS:
            slot = "username"
            break
    if not slot:
        return None
    value = {
        w for w in words
        if w not in _NAME_TEMPLATE_WORDS and w not in _STOPWORDS and len(w) >= 2
    }
    return (slot, value) if value else None


def _name_slot_tokens(text: str):
    slot = _name_slot(text)
    return slot[1] if slot else None


def _name_vals_close(a: set, b: set) -> bool:
    """True when two name values state the same name: identical, or one is a
    strict refinement of the other where the larger value is a clean name
    (<=4 alphabetic tokens). Guards against merging a username into a fact
    like 'a server named Odysseus ... with username pewds'."""
    if a == b:
        return True
    if not a or not b:
        return False
    bigger = a if len(a) >= len(b) else b
    clean = len(bigger) <= 4 and all(t.isalpha() for t in bigger)
    return clean and (a <= b or b <= a)


def _is_text_duplicate(new_text: str, existing: list, threshold: float = 0.6) -> bool:
    """Check if new_text states the same fact as an existing memory.

    Three tests, cheapest first: symmetric Jaccard over content tokens,
    containment (one fact is a strict refinement of the other), and a
    name/username-slot match. The naive whole-string comparison this replaces
    kept punctuation (so "Alex." != "alex") and missed short-vs-full names
    ("Felix" vs "FELIX ARVID ULF KJELLBERG" scored 0.43).
    """
    new_tokens = _content_tokens(new_text)
    if not new_tokens:
        return False
    new_slot = _name_slot(new_text)
    for entry in _memory_dicts(existing):
        old_text = entry.get("text", "")
        old_tokens = _content_tokens(old_text)
        if not old_tokens:
            continue
        intersection = new_tokens & old_tokens
        if not intersection:
            continue
        union = new_tokens | old_tokens
        if len(intersection) / len(union) >= threshold:
            return True
        # Containment: one fact is a strict refinement of the other. Guard on
        # the shorter side so two-token facts ("Likes Python") are not merged
        # into longer sentences that merely start the same way.
        if len(intersection) >= 3 and len(intersection) / min(len(new_tokens), len(old_tokens)) >= 0.85:
            return True
        # Name slot: both state the same kind of name and the values match
        # (short vs full name, or the same name behind different phrasing).
        old_slot = _name_slot(old_text)
        if new_slot and old_slot and new_slot[0] == old_slot[0]:
            if _name_vals_close(new_slot[1], old_slot[1]):
                return True
    return False


def _name_enrichment_target(new_text: str, existing: list):
    """Return an existing entry whose name value is a strict subset of the
    new fact's, so the fuller name replaces it in place; else None."""
    ns = _name_slot(new_text)
    if not ns:
        return None
    slot, new_val = ns
    best = None
    for entry in _memory_dicts(existing):
        old_slot = _name_slot(entry.get("text", ""))
        if not old_slot or old_slot[0] != slot:
            continue
        old_val = old_slot[1]
        if old_val < new_val and _name_vals_close(old_val, new_val) and len(new_val) <= 4 and all(t.isalpha() for t in new_val):
            if best is None or len(entry.get("text", "")) < len(best.get("text", "")):
                best = entry
    return best


def _parse_extraction_json(raw: str) -> list:
    """Parse the extraction LLM's reply into a list of facts, tolerating
    reasoning-model noise.

    The model emits <think>…</think> (and sometimes a prose preamble or a
    ```json fence) AROUND the JSON array; without stripping it, json.loads
    bombs and the run silently yields "0 candidates". Pure str -> list (no
    LLM/network); returns [] on any parse failure instead of raising.
    """
    text = (raw or "").strip()
    try:
        from ..textutil import strip_think as _strip_think
        text = _strip_think(text, prose=True, prompt_echo=True).strip()
    except Exception:
        pass
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    # JSON may still be embedded in surrounding commentary (leading prose or
    # trailing remarks like "[...] Done!") — slice from the first '[' to the
    # last ']' whenever both exist. Slice unconditionally: a reply that starts
    # with '[' can still carry trailing commentary that breaks json.loads.
    _start = text.find("[")
    _end = text.rfind("]")
    if 0 <= _start < _end:
        text = text[_start : _end + 1]

    try:
        facts = json.loads(text)
    except json.JSONDecodeError:
        logger.debug("Memory extraction returned non-JSON: %r", (raw or "")[:120])
        return []
    except Exception:
        logger.debug("Memory extraction returned non-JSON: %r", (raw or "")[:120])
        return []
    return facts if isinstance(facts, list) else []

