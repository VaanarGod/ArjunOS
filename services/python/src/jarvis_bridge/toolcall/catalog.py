"""Which tools exist right now, and which of them a model should be shown this turn.

The catalog is a LIVE view: it asks its source (the MCP manager) every time, so servers that connect, reconnect or change their tool list are
reflected without any registration step, and nothing about any tool is written into the code.

Selection is for small models. Showing every tool with every argument would fill a 4B model's context before the user's question. So:
  1. tools that take the same arguments are shown once (eight weather-forecast variants become one line plus their names);
  2. tools are ranked by how well their name, description and argument names match what the user just asked;
  3. the best matches get a full card, as many as fit a character budget; the rest are listed by name only;
  4. tools the server's own guidance points at ("resolve place names with `geocoding` first") are promoted, because a chain of calls needs both ends;
  5. a model can ask for more with find_tools, or by naming a listed tool, which answers with that tool's card instead of running it blind.
"""
from __future__ import annotations
import math, re
from dataclasses import dataclass, field
from typing import Callable, Iterable
from . import render
from .spec import ToolSpec

_STOP = frozenset("the a an and or of to in on for with from by at is are was be me my you your it its this that what whats how can could would please show tell give get find use using need want any some about do does did i we us our there their".split())
INDEX_MAX_NAMES = 40
MAX_SIBLINGS = 8                    # tools shown as "same arguments" on one card; any others in the group are still listed by name
GROUP_SIMILARITY = 0.2              # tools share a card only if their arguments match AND their descriptions overlap this much


def stem(w: str) -> str:
    for suf in ("ing", "ies", "es", "ed", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf): return w[:-len(suf)] + ("y" if suf == "ies" else "")
    return w


def tokens(text: str) -> list:
    t = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text or "").lower()
    return [stem(w) for w in re.split(r"[^a-z0-9]+", t) if len(w) > 1 and w not in _STOP]


@dataclass
class Card:
    spec: ToolSpec
    text: str                                   # the signature line (and a short description)
    siblings: list = field(default_factory=list)   # other tools that take exactly the same arguments

    @property
    def members(self) -> list: return [self.spec, *self.siblings]


@dataclass
class Selection:
    cards: list                                 # full cards: the model can call these right away
    index: list                                 # ToolSpecs listed by name only
    instructions: dict                          # server -> short excerpt of the server's own guidance
    total: int
    chars: int = 0
    hidden_index: int = 0                       # index entries not even named (too many)

    def callable_specs(self) -> list: return [m for c in self.cards for m in c.members]

    def _with_index(self, extra: list) -> tuple:
        names = extra + self.index
        return names[:INDEX_MAX_NAMES], self.hidden_index + max(0, len(names) - INDEX_MAX_NAMES)

    def trimmed(self, max_siblings: int) -> "Selection":
        """The same cards with fewer 'same arguments' tools on each; the ones taken off are listed by name instead."""
        moved = [m for c in self.cards for m in c.siblings[max_siblings:]]
        idx, hidden = self._with_index(moved)
        return Selection([Card(c.spec, c.text, c.siblings[:max_siblings]) for c in self.cards], idx, self.instructions, self.total, self.chars, hidden)

    def without_last(self, keep: set, floor: int = 1) -> "Selection | None":
        """One card fewer: the last one that was not asked for by name, never among the first `floor` cards. None when there is nothing left to drop."""
        for i in range(len(self.cards) - 1, floor - 1, -1):
            c = self.cards[i]
            if not any(m.qualified in keep for m in c.members):
                idx, hidden = self._with_index(c.members)
                return Selection(self.cards[:i] + self.cards[i + 1:], idx, self.instructions, self.total, self.chars, hidden)
        return None


class ToolCatalog:
    def __init__(self, source: Callable[[], Iterable[ToolSpec]], instructions_for: Callable[[str], str] = lambda server: ""):
        self._source, self._instructions = source, instructions_for

    # ---------------------------------------------------------------- lookups
    def specs(self) -> list: return list(self._source())

    def get(self, qualified: str) -> ToolSpec | None:
        return next((s for s in self.specs() if s.qualified == qualified), None)

    def instructions(self, server: str) -> str: return self._instructions(server) or ""

    def resolve(self, name: str, allowed: Iterable[str] | None = None) -> tuple:
        """(spec, how, suggestions). A model may write the full name, or just the tool's own name when exactly one tool has it; nothing else resolves.
        `allowed` limits resolution to the tools actually shown to the model."""
        pool = [s for s in self.specs() if allowed is None or s.qualified in set(allowed)]
        name = (name or "").strip()
        exact = [s for s in pool if s.qualified == name]
        if exact: return exact[0], "exact", []
        bare = [s for s in pool if s.name == name]
        if len(bare) == 1: return bare[0], "unprefixed", []
        import difflib
        names = [s.qualified for s in pool]
        return None, "ambiguous" if len(bare) > 1 else "unknown", difflib.get_close_matches(name, names, n=3, cutoff=0.5) or (names[:5] if len(names) <= 5 else [])

    # ---------------------------------------------------------------- ranking
    def rank(self, query: str, specs: list | None = None) -> list:
        """[(score, spec)] best first. Plain word overlap weighted by how rare a word is across tools; no model, no network."""
        specs = specs if specs is not None else self.specs()
        q = set(tokens(query))
        if not q or not specs: return [(0.0, s) for s in specs]
        docs = []
        for s in specs:
            props = s.input_schema.get("properties") if isinstance(s.input_schema, dict) and isinstance(s.input_schema.get("properties"), dict) else {}
            docs.append((set(tokens(s.name)), set(tokens(s.description or s.title)), {t for k in props for t in tokens(k)}))
        n = len(specs)
        df = {w: sum(1 for d in docs if any(w in part for part in d)) for w in q}
        out = []
        for s, (name_t, desc_t, arg_t) in zip(specs, docs):
            score = sum(math.log(1 + n / max(df[w], 1)) * (3.0 if w in name_t else 0) + math.log(1 + n / max(df[w], 1)) * (1.0 if w in desc_t else 0)
                        + math.log(1 + n / max(df[w], 1)) * (1.5 if w in arg_t else 0) for w in q)
            out.append((score, s))
        return sorted(out, key=lambda x: (-x[0], len(x[1].name), x[1].qualified))

    def search(self, query: str, limit: int = 5) -> list:
        return [s for sc, s in self.rank(query)[:limit] if sc > 0]

    # ---------------------------------------------------------------- selection
    def select(self, query: str, budget: int, expanded: Iterable[str] = ()) -> Selection:
        specs = self.specs()
        if not specs: return Selection([], [], {}, 0)
        expanded = set(expanded)
        scored = self.rank(query, specs)
        score_of = {s.qualified: sc for sc, s in scored}
        prefer = frozenset(tokens(query))
        order: list = []                                                  # groups best-first; scored is best-first, so the first member of a group is its head
        for sc, s in scored:
            key = (s.server, render.group_key(s))
            for g in order:
                if (g[0].server, render.group_key(g[0])) == key and len(g) <= MAX_SIBLINGS and _similar(g[0], s) >= GROUP_SIMILARITY:
                    g.append(s); break
            else: order.append([s])
        order_heads = [g[0] for g in order]

        def build(g: list, tier: tuple) -> Card:
            opt, desc = tier
            return Card(g[0], render.card(g[0], desc_chars=desc, max_optional=opt, prefer=prefer), g[1:])

        def size(c: Card) -> int:
            return len(c.text) + 1 + (len("  same arguments: " + ", ".join(m.qualified for m in c.siblings[:8])) + 1 if c.siblings else 0)

        # which groups get a card: expanded ones, the top match, tools the server's own guidance names, then the rest by score; as many as fit
        by_server_instr = {sv: self.instructions(sv) for sv in {s.server for s in specs}}
        chosen: list = []

        def want(g):
            if g not in chosen: chosen.append(g)
        for g in order:
            if any(m.qualified in expanded for m in g): want(g)
        relevant = [g for g in order if score_of[g[0].qualified] > 0]
        if len(specs) <= 3: relevant = order                              # a handful of tools: show them all, it is cheap
        if relevant: want(relevant[0])
        if relevant:
            # a tool that PRODUCES what the best match REQUIRES (its description mentions the required argument names, while it needs none of them itself):
            # a chain of calls needs both ends, and the request alone ("weather in Cary") never mentions the first step
            top = relevant[0][0]
            need = {t for r in (top.input_schema.get("required") or []) if isinstance(r, str) for t in tokens(r)}
            providers = []
            for g in order:
                h = g[0]
                if h.qualified == top.qualified or not need: continue
                req = {t for r in (h.input_schema.get("required") or []) if isinstance(r, str) for t in tokens(r)}
                hit = need & set(tokens(h.description or h.title))
                if hit and not (need & req): providers.append((len(hit), g))
            for _, g in sorted(providers, key=lambda x: -x[0])[:2]: want(g)
        if relevant:
            top_server = relevant[0][0].server
            names = set(re.findall(r"`([A-Za-z0-9_.-]{2,80})`", by_server_instr.get(top_server, "")[:600]))
            for g in order:
                if g[0].server == top_server and any(m.name in names for m in g) and len([x for x in chosen]) < 4: want(g)
        for g in relevant: want(g)

        for tier in ((render.MAX_OPTIONAL_SHOWN, 150), (5, 100), (3, 70)):
            instr_used = 0
            instr: dict = {}
            cards: list = []
            used = 0
            for i, g in enumerate(chosen):
                c = build(g, tier)
                extra = 0
                if g[0].server not in instr and by_server_instr.get(g[0].server):
                    ex = _excerpt(by_server_instr[g[0].server], 420 if tier[0] >= 5 else 240)
                    if ex: extra = len(ex) + 20
                if cards and used + size(c) + extra > budget: continue                 # the first card is always kept
                cards.append(c); used += size(c) + extra
                if extra and g[0].server not in instr: instr[g[0].server] = _excerpt(by_server_instr[g[0].server], 420 if tier[0] >= 5 else 240)
            if used <= budget or tier[0] == 3: break
        carded = {m.qualified for c in cards for m in c.members}
        rest = [s for s in order_heads if s.qualified not in carded] + [m for g in order for m in g[1:] if m.qualified not in carded and g[0].qualified not in carded]
        index = rest[:INDEX_MAX_NAMES]
        return Selection(cards, index, instr, len(specs), used, hidden_index=max(0, len(rest) - INDEX_MAX_NAMES))


def _similar(a: ToolSpec, b: ToolSpec) -> float:
    """How much two tools' descriptions overlap (0..1), so tools that only happen to share an argument list are not merged."""
    x, y = set(tokens(a.description or a.title)), set(tokens(b.description or b.title))
    return len(x & y) / max(1, len(x | y))


def _excerpt(text: str, n: int) -> str:
    """The opening of a server's own guidance, cut at a sentence or line end."""
    t = (text or "").strip()
    if not t: return ""
    t = re.split(r"\n\s*\n", t)[0] if len(re.split(r"\n\s*\n", t)[0]) >= 40 else t
    t = re.sub(r"\s+", " ", t)
    if len(t) <= n: return t
    cut = t[:n]
    end = cut.rfind(". ")
    return cut[:end + 1] if end >= n * 0.4 else cut.rsplit(" ", 1)[0] + "..."
