# SPDX-License-Identifier: Apache-2.0
# Idea adapted from Dodaios dodaios/artifacts (one place for everything the assistant produced); written for ArjunOS.
"""Outputs gallery: one list of everything agents produced — saved specialist outputs and routine results (kept here), plus
Workspace documents and notes, research reports, crew reports and files created in the workspace folder (read live)."""
from __future__ import annotations
import json, os, re, time
from pathlib import Path
from .jsonstore import JsonFile, new_id, valid_id

MAX_OUTPUTS = 2000
MAX_TEXT = 400_000
KINDS = ("document", "note", "research", "crew", "file", "agent", "routine")


class OutputStore:
    """Outputs that have no other home (specialist results, routine results, crew reports) as Markdown files + an index."""
    def __init__(self, root: Path):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.index = JsonFile(self.root / "outputs.json", {"outputs": []})

    def add(self, *, kind: str, title: str, text: str, agent_id: str = "", source_ref: str = "") -> dict:
        if kind not in KINDS: raise ValueError("unknown output kind")
        oid = new_id("out")
        (self.root / f"{oid}.md").write_text(text[:MAX_TEXT], encoding="utf-8")
        row = {"id": oid, "kind": kind, "title": (title or "Untitled").strip()[:200], "agent_id": agent_id, "source_ref": source_ref,
               "created": time.time(), "chars": len(text)}
        def f(d):
            if source_ref and any(o.get("source_ref") == source_ref for o in d.get("outputs", [])): return None
            d.setdefault("outputs", []).append(row); d["outputs"] = d["outputs"][-MAX_OUTPUTS:]; return row
        return self.index.update(f) or row

    def all(self) -> list:
        return self.index.read().get("outputs", [])

    def text(self, oid: str) -> str:
        if not valid_id(oid): raise KeyError(oid)
        try: return (self.root / f"{oid}.md").read_text(encoding="utf-8")
        except OSError: raise KeyError(oid)

    def delete(self, oid: str) -> bool:
        if not valid_id(oid): return False
        def f(d):
            n = len(d.get("outputs", [])); d["outputs"] = [o for o in d.get("outputs", []) if o["id"] != oid]; return len(d["outputs"]) < n
        ok = self.index.update(f)
        try: (self.root / f"{oid}.md").unlink()
        except FileNotFoundError: pass
        return ok


def _ts(v) -> float:
    if isinstance(v, (int, float)): return float(v)
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def gallery(store: OutputStore, *, documents=None, notes=None, research=None, workspace: Path | None = None, kind: str = "", q: str = "") -> list:
    """Every output, newest first. Each row: id, kind, title, created, where (how the app opens it), preview."""
    rows: list = []
    for o in store.all():
        rows.append({**o, "where": "studio", "preview": ""})
    try:
        for d in (documents.library() if documents else []):
            rows.append({"id": d["id"], "kind": "document", "title": d.get("title") or "Untitled", "created": _ts(d.get("updated_at")), "where": "documents",
                         "chars": d.get("words", 0)})
    except Exception: pass
    try:
        for n in (notes.list() if notes else []):
            rows.append({"id": n["id"], "kind": "note", "title": n.get("title") or (n.get("content") or "")[:60] or "Note", "created": _ts(n.get("updated_at")),
                         "where": "notes"})
    except Exception: pass
    try:
        for r in (research.library() if research else []):
            if r.get("status") in ("done", "completed", "complete"):
                rows.append({"id": r["id"], "kind": "research", "title": r.get("query") or "Research", "created": _ts(r.get("completed_at") or r.get("started_at")),
                             "where": "research"})
    except Exception: pass
    if workspace is not None:
        try:
            base = Path(workspace)
            for p in sorted(base.rglob("*"))[:3000]:
                rel = p.relative_to(base)
                if not p.is_file() or rel.parts[0] in (".tmp", "agents", "programs") or any(part.startswith(".") for part in rel.parts): continue
                rows.append({"id": str(rel), "kind": "file", "title": str(rel), "created": p.stat().st_mtime, "where": "file", "path": str(p), "chars": p.stat().st_size})
        except Exception: pass
    if kind: rows = [r for r in rows if r["kind"] == kind]
    if q: rows = [r for r in rows if q.lower() in (r.get("title") or "").lower()]
    return sorted(rows, key=lambda r: -(r.get("created") or 0))
