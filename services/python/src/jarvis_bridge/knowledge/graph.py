# SPDX-License-Identifier: AGPL-3.0-only
"""The knowledge graph: the knowledge base folder as nodes (notes) and edges ([[wikilinks]]), for the 3D map in the app.

Pure functions. Rows from the vault index go in, one JSON-ready dict comes out. Nothing here reads a file, a message or a source: the index
already holds every note's title, tags and links, so drawing the map costs a few milliseconds and never touches the user's data again.

Rules (each one is tested):
  * a link resolves exactly as `VaultIndex.resolve` resolves it (full path, else the shortest path with that note name, else an alias),
    so a click on the map and a click in a note always lead to the same note;
  * one edge per pair of notes, whichever way the links point; links to notes that do not exist are counted, never drawn; self-links are dropped;
  * the generated README links to every note (it is the folder's table of contents). Those links carry no information about how topics relate
    and would pull the whole map into a ball, so they are flagged (`kind` 1) and the app hides them by default;
  * a very large folder is cut to the most connected, most recent notes (`truncated`), because a map nobody can read helps nobody;
  * the `version` is a fingerprint of the folder as the index sees it: the app asks "is there anything new?" and gets a one-line answer.
"""
from __future__ import annotations
import colorsys, hashlib, re
from ..security.redact import redact_text

MAX_NODES = 4000
MAX_TAGS = 60
EXCERPT = 150

# The folders ArjunOS itself writes get fixed colours; any other folder gets a stable colour from its name, so a colour never changes between runs.
CATEGORY_ORDER = ("Overview", "Topics", "People", "Groups", "Documents", "Notes", "Photos", "Timeline")   # Timeline: knowledge bases built before topics
CATEGORY_COLORS = {"Overview": "#E8ECF4", "Topics": "#6FD3E0", "People": "#5AA9FF", "Groups": "#A78BFA", "Documents": "#F5B14C", "Notes": "#5EDC9A", "Photos": "#F07CA8", "Timeline": "#7FA7C9", "Loose notes": "#9AA3B5"}


def color_for(name: str) -> str:
    if name in CATEGORY_COLORS: return CATEGORY_COLORS[name]
    hue = int(hashlib.sha1(name.encode("utf-8")).hexdigest()[:6], 16) % 360 / 360.0
    r, g, b = colorsys.hls_to_rgb(hue, 0.66, 0.62)
    return "#%02X%02X%02X" % (round(r * 255), round(g * 255), round(b * 255))


def category_of(rel: str, *, generated: bool = False) -> str:
    """The top-level folder is the category. A note at the root is the generated overview (its README) or a 'loose note'."""
    parts = rel.split("/")
    if len(parts) > 1: return parts[0]
    return "Overview" if generated and parts[0].lower().startswith("readme") else "Loose notes"


def is_index(rel: str, generated) -> bool:
    """The generated table of contents (the README ArjunOS wrote at the root of the folder). A README of the user's own is just a note."""
    return "/" not in rel and rel.lower().startswith("readme") and rel in generated


def folder_of(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


# ---------------------------------------------------------------- link resolution (same rules as VaultIndex.resolve, without a query per link)
class Resolver:
    def __init__(self, notes: list):
        self.by_key = {n["key"]: n["rel"] for n in notes}
        stems: dict = {}
        self.alias: dict = {}
        order = sorted(notes, key=lambda n: (len(n["rel"]), -float(n["mtime"] or 0), n["rel"]))        # shortest path first, then the most recently changed
        for n in order:
            stems.setdefault(n["key"].rsplit("/", 1)[-1], n["rel"])
            for a in (n["aliases"] or "").split("\n"):
                a = a.strip().lower()
                if a: self.alias.setdefault(a, n["rel"])
        self.stems = stems

    def resolve(self, ref_key: str) -> str | None:
        key = (ref_key or "").strip().lower()
        if not key: return None
        hit = self.by_key.get(key)
        if hit: return hit
        hit = self.stems.get(key.rsplit("/", 1)[-1])
        return hit or self.alias.get(key)


# ---------------------------------------------------------------- the graph
def fingerprint(notes: list, generated, max_nodes: int) -> str:
    h = hashlib.sha1()
    for n in sorted(notes, key=lambda n: n["rel"]):
        h.update(f"{n['rel']}\0{n['mtime']}\0{n['size']}\0".encode("utf-8", "replace"))
    h.update(f"|{len(generated)}|{max_nodes}".encode())
    return h.hexdigest()[:16]


def empty(root: str = "", exists: bool = False) -> dict:
    return {"version": "empty", "unchanged": False, "root": root, "exists": exists, "total": 0, "truncated": False, "nodes": [], "edges": [], "categories": [], "tags": [],
            "stats": {"notes": 0, "links": 0, "orphans": 0, "unresolved": 0}, "indexing": False}


def build(notes: list, links: list, *, generated=frozenset(), root: str = "", known: str | None = None, max_nodes: int = MAX_NODES, indexing: bool = False) -> dict:
    """The whole map. With `known` equal to the current version the answer is just {"version", "unchanged": true}."""
    generated = set(generated)
    version = fingerprint(notes, generated, max_nodes)
    if known and known == version: return {"version": version, "unchanged": True}
    if not notes: return {**empty(root, True), "indexing": indexing}

    role = {n["rel"]: ("index" if is_index(n["rel"], generated) else "note") for n in notes}
    res = Resolver(notes)
    present = set(role)
    pairs: dict = {}
    unresolved = 0
    for src, dst in links:
        if src not in present: continue
        tgt = res.resolve(dst)
        if tgt is None: unresolved += 1; continue
        if tgt == src: continue
        key = (src, tgt) if src < tgt else (tgt, src)
        kind = 1 if role[src] == "index" else 0                                  # only the generated table of contents makes index links
        pairs[key] = min(pairs.get(key, kind), kind)

    total = len(notes)
    keep = notes
    if total > max_nodes:                                                        # the most connected, then the most recently changed, notes
        deg: dict = {}
        for (a, b), kind in pairs.items():
            if kind == 0: deg[a] = deg.get(a, 0) + 1; deg[b] = deg.get(b, 0) + 1
        ranked = sorted(notes, key=lambda n: (role[n["rel"]] != "index", -deg.get(n["rel"], 0), -float(n["mtime"] or 0), n["rel"]))
        keep = ranked[:max_nodes]
    keep = sorted(keep, key=lambda n: n["rel"])                                  # a stable order, so the app can match nodes between updates
    index_of = {n["rel"]: i for i, n in enumerate(keep)}

    edges, degree = [], [0] * len(keep)
    for (a, b), kind in sorted(pairs.items()):
        if a in index_of and b in index_of:
            i, j = index_of[a], index_of[b]
            edges.append([i, j, kind])
            if kind == 0: degree[i] += 1; degree[j] += 1

    nodes, cats, tag_counts = [], {}, {}
    for i, n in enumerate(keep):
        rel = n["rel"]
        cat = category_of(rel, generated=rel in generated)
        tags = n["tags"].split() if n["tags"] else []
        for t in tags: tag_counts[t] = tag_counts.get(t, 0) + 1
        cats[cat] = cats.get(cat, 0) + 1
        nodes.append({"id": rel, "title": n["title"], "category": cat, "folder": folder_of(rel), "tags": tags, "size": int(n["size"] or 0), "mtime": float(n["mtime"] or 0),
                      "degree": degree[i], "origin": "arjunos" if rel in generated else "yours", "role": role[rel]})
    order = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    categories = [{"name": c, "count": k, "color": color_for(c)} for c, k in sorted(cats.items(), key=lambda kv: (order.get(kv[0], 99), kv[0].lower()))]
    tags = [{"tag": t, "count": c} for t, c in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_TAGS]]
    orphans = sum(1 for i, n in enumerate(nodes) if n["degree"] == 0 and n["role"] != "index")
    return {"version": version, "unchanged": False, "root": root, "exists": True, "total": total, "truncated": total > len(keep), "nodes": nodes, "edges": edges,
            "categories": categories, "tags": tags, "indexing": indexing,
            "stats": {"notes": len(nodes), "links": sum(1 for e in edges if e[2] == 0), "orphans": orphans, "unresolved": unresolved}}


def similar_edges(nodes: list, pairs: list) -> list:
    """[(rel a, rel b, cosine)] -> [[node index a, node index b, cosine]] for notes on the map. Kept apart from `edges`:
    a meaning edge is a suggestion, not a link the user wrote, so the app shows them only when asked."""
    at = {n["id"]: i for i, n in enumerate(nodes)}
    return [[at[a], at[b], c] for a, b, c in pairs if a in at and b in at]


# ---------------------------------------------------------------- search excerpts
_WORD = re.compile(r"\w+", re.UNICODE)


def excerpt(text: str, words: list, width: int = EXCERPT) -> str:
    """A short, single-line snippet around the first search word found in `text` (secrets removed)."""
    flat = " ".join(redact_text((text or "").strip()).split())
    flat = re.sub(r"^#+\s*", "", flat)
    if len(flat) <= width: return flat
    low, at = flat.lower(), -1
    for w in words:
        i = low.find(w.lower())
        if i != -1 and (at == -1 or i < at): at = i
    start = 0 if at == -1 else max(0, at - width // 3)
    if start: start = flat.rfind(" ", 0, start) + 1 or start                     # begin at a word boundary
    end = min(len(flat), start + width)
    if end < len(flat): end = flat.rfind(" ", start, end) if flat.rfind(" ", start, end) > start else end
    return ("…" if start else "") + flat[start:end].strip() + ("…" if end < len(flat) else "")
