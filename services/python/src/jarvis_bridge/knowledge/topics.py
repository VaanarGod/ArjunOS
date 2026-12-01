# SPDX-License-Identifier: AGPL-3.0-only
"""Topics for the knowledge base: every kept item gets one short topic (GIS, AP Exams, Family, Friends, ...), chosen by the LOCAL knowledge model
from the item's title and summary only. Topic notes replace the old month (Timeline) hubs; dates only order the entries inside a topic.

Topics are cached per item (knowledge.db meta "topics"), so a rebuild asks the model only about new items, in small batches. Existing topic names are
offered back to the model so it reuses them instead of inventing near-duplicates. Without a model (or when it fails) a plain fallback is used:
the file's folder, the Apple Notes folder, or "Conversations" for chats.
"""
from __future__ import annotations
import json, os, re
from .kbvault import CHAT_KINDS, chat_label, clean_text, safe_name, topic_fallback as fallback

BATCH = 25
MAX_TOPICS = 30                       # offered back to the model; a few broad topics read better than many tiny ones
_WORD = re.compile(r"[A-Za-z0-9&+'.-]+")


def tidy(t: str) -> str:
    """'  gis ' -> 'GIS'-safe display: trimmed, at most 4 words, first letters raised (all-caps words like GIS and AP stay)."""
    words = _WORD.findall(str(t or ""))[:4]
    while words and words[-1].lower() in ("&", "and", "or", "of", "the", "+", "-"): words.pop()     # "AP Physics Units &" -> "AP Physics Units"
    if not words: return ""
    out = " ".join(w if (w.isupper() or any(c.isupper() for c in w[1:])) else w[:1].upper() + w[1:] for w in words)
    return safe_name(out, 40)


def prompt(batch: list, known: list) -> str:
    lines = []
    for i, n in enumerate(batch, 1):
        who = f" with {clean_text(n.folder)}" if n.kind in CHAT_KINDS else ""
        src = f"{chat_label(n.kind)} chat{who}" if n.kind in CHAT_KINDS else {"note": "Apple Note", "photo": "a day of photos"}.get(n.kind, "document")
        lines.append(f"{i}. [{src}] {clean_text(n.title)}: {clean_text(n.summary)[:240]}")
    return ("Sort these items from a person's knowledge base into a FEW BROAD TOPICS. A topic is a subject or life area of 1 to 3 words that many items "
            "can share, like "
            "\"GIS\", \"AP Exams\", \"AI Projects\", \"Family\", \"Friends\", \"School\", \"Health\", \"Travel\", \"Money\". Never use a date, a month or a file "
            "type as a topic, and never a single document's title: name the area it belongs to (a history chapter goes under the class, e.g. \"AP World History\"). Chats with relatives go under Family, chats with friends under Friends, unless the chat is clearly about one subject. "
            "Reuse an existing topic when it fits"
            + (f" (existing: {', '.join(known[:MAX_TOPICS])})" if known else "") + ".\n\n"
            "ITEMS:\n" + "\n".join(lines) + "\n\n"
            'Answer with JSON only: {"topics": [{"i": 1, "topic": "..."}, ...]} with one entry per item.')


def parse(text: str, size: int) -> dict:
    """{item number: topic} from the model's answer; anything unreadable is simply missing."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try: rows = json.loads(m.group(0)).get("topics", []) if m else []
    except (ValueError, AttributeError): rows = []
    out = {}
    for r in rows if isinstance(rows, list) else []:
        try: i = int(r.get("i"))
        except (TypeError, ValueError, AttributeError): continue
        t = tidy(r.get("topic", ""))
        if 1 <= i <= size and t and not re.fullmatch(r"[\d\s.-]+|(?i:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s*\d*)", t): out[i] = t
    return out


async def assign(notes: list, cached: dict, generate=None, embed=None) -> tuple:
    """({item_id: topic} for every note, {item_id: topic} chosen by the model, to cache). Cached answers are kept; new items go to the model
    in batches; what the model leaves out (or every item, without a model) falls back. `embed` (texts -> unit vectors, e.g. nomic-embed-text)
    folds one-off topics into the nearest big topic by meaning; without it the model is asked to pick."""
    have = {n.item_id: cached[n.item_id] for n in notes if cached.get(n.item_id)}
    todo = sorted((n for n in notes if n.item_id not in have), key=lambda n: n.item_date, reverse=True)
    if generate is not None:
        for s in range(0, len(todo), BATCH):
            batch = todo[s:s + BATCH]
            known = _ranked(have)
            try: got = parse(await generate(prompt(batch, known), json=True), len(batch))
            except Exception: got = {}
            canon = {k.lower(): k for k in known}
            for i, n in enumerate(batch, 1):
                have[n.item_id] = canon.get(got[i].lower(), got[i]) if i in got else fallback(n)   # a miss is not asked again every build
    if generate is not None and len(set(have.values())) > MERGE_ABOVE:
        folded = (await _refold_by_meaning(notes, have, embed)) if embed is not None else None
        have = folded if folded is not None else await _refold(notes, have, generate)
    learned = dict(have)
    for n in notes:
        if n.item_id not in have: have[n.item_id] = fallback(n)
    return have, learned


MERGE_ABOVE = 12                      # more distinct topics than this: the small ones are folded into the big ones
CORE = 15                             # at most this many big topics stay
CORE_MIN = 2                          # a topic needs this many items to count as big


async def _refold(notes: list, have: dict, generate) -> dict:
    """Small models name many one-off topics. Keep the biggest ones, and ask the model to put each item of a one-off topic into one of them
    (only names from that list are accepted; an item that fits none keeps its own topic)."""
    core = [t for t, c in _counts(have)[:CORE] if c >= CORE_MIN]
    if len(core) < 3: return have
    stray = [n for n in notes if n.item_id in have and have[n.item_id] not in core]
    canon = {t.lower(): t for t in core}
    out = dict(have)
    for s in range(0, len(stray), BATCH):
        batch = stray[s:s + BATCH]
        try: got = parse(await generate(pick_prompt(batch, core), json=True), len(batch))
        except Exception: got = {}
        for i, n in enumerate(batch, 1):
            if i in got and got[i].lower() in canon: out[n.item_id] = canon[got[i].lower()]
    return out


FOLD_MIN_COSINE = 0.45                 # nomic-embed-text: below this an item is not close to any big topic and keeps its own


async def _refold_by_meaning(notes: list, have: dict, embed):
    """Fold one-off topics into the big topic whose items are closest in meaning (centroid of each big topic's items). None when embedding fails,
    so the caller falls back to asking the model."""
    import asyncio, math
    core = [t for t, c in _counts(have)[:CORE] if c >= CORE_MIN]
    if len(core) < 3: return have
    items = [n for n in notes if n.item_id in have]
    try: vecs = await asyncio.to_thread(embed, [f"{n.title}. {n.summary}"[:1000] for n in items])
    except Exception: return None
    if len(vecs) != len(items): return None
    dim = len(vecs[0]) if vecs else 0
    cents = {}
    for t in core:
        members = [v for n, v in zip(items, vecs) if have[n.item_id] == t]
        c = [sum(v[i] for v in members) for i in range(dim)]
        norm = math.sqrt(sum(x * x for x in c)) or 1.0
        cents[t] = [x / norm for x in c]
    out = dict(have)
    for n, v in zip(items, vecs):
        if have[n.item_id] in core: continue
        best, score = max(((t, sum(a * b for a, b in zip(v, c))) for t, c in cents.items()), key=lambda x: x[1])
        if score >= FOLD_MIN_COSINE: out[n.item_id] = best
    return out


def pick_prompt(batch: list, core: list) -> str:
    lines = [f"{i}. {clean_text(n.title)}: {clean_text(n.summary)[:200]}" for i, n in enumerate(batch, 1)]
    return ("Put each item into ONE of these topics, copying the topic name exactly: " + ", ".join(core) + ". "
            "Pick the closest one; use \"none\" only if nothing is close.\n\nITEMS:\n" + "\n".join(lines) + "\n\n"
            'Answer with JSON only: {"topics": [{"i": 1, "topic": "..."}, ...]} with one entry per item.')


def _counts(topics: dict) -> list:
    counts: dict = {}
    for t in topics.values(): counts[t] = counts.get(t, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def _ranked(topics: dict) -> list:
    counts: dict = {}
    for t in topics.values(): counts[t] = counts.get(t, 0) + 1
    return [t for t, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
