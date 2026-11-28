# SPDX-License-Identifier: Apache-2.0
# Idea adapted from Dodaios dodaios/agents/registry.py and its agent templates (long-lived named agents, each with its own
# instructions, chat and routines); written for ArjunOS on top of its personas, routines and learning modules.
"""Specialist agents: long-lived named agents (researcher, writer, …), each with a persistent chat, its own system prompt,
its own routines (kind "agent" in the routine scheduler) and saved outputs (the Outputs gallery)."""
from __future__ import annotations
import json, re, shutil, time, uuid
from pathlib import Path
from .jsonstore import JsonFile, new_id, valid_id

MAX_AGENTS = 40
MAX_HISTORY = 400            # messages kept in one agent's chat file
TEMPLATES = {
    "researcher": {"name": "Researcher", "icon": "doc.text.magnifyingglass", "description": "Finds, checks and summarises information with sources.",
                   "system_prompt": "You research questions thoroughly. Search when facts may have changed, compare several sources, quote exact figures, "
                                    "separate what sources say from your own reading, and end with a short list of sources. Say plainly what you could not verify."},
    "writer": {"name": "Writer", "icon": "pencil.and.outline", "description": "Drafts and edits clear prose in your voice.",
               "system_prompt": "You write and edit. Ask for the audience and purpose if they are unclear. Prefer short sentences, concrete words and "
                                "active voice. When editing, keep the author's meaning and voice and list the main changes you made."},
    "coder": {"name": "Coding helper", "icon": "chevron.left.forwardslash.chevron.right", "description": "Explains, reviews and writes code.",
              "system_prompt": "You help with software. Read the project's context files first. Give complete, runnable code with the language on each "
                               "block, explain trade-offs briefly, and never claim code was run unless a tool result shows it."},
    "planner": {"name": "Planner", "icon": "calendar.badge.clock", "description": "Turns goals into plans, checklists and schedules.",
                "system_prompt": "You turn goals into concrete plans: steps with owners, dates and the first next action. Keep plans short and realistic, "
                                 "and point out risks and dependencies."},
}


class SpecialistStore:
    def __init__(self, root: Path):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.index = JsonFile(self.root / "agents.json", {"agents": []})

    # ---- agents ----
    def all(self) -> list:
        return self.index.read().get("agents", [])

    def get(self, aid: str | None) -> dict | None:
        return next((a for a in self.all() if a["id"] == aid), None) if aid else None

    def _clean(self, f: dict, old: dict | None = None) -> dict:
        a = dict(old or {})
        for k, n in (("name", 60), ("description", 300), ("icon", 60), ("model", 300), ("project_folder", 1000)):
            if f.get(k) is not None: a[k] = str(f[k]).strip()[:n]
        if f.get("system_prompt") is not None: a["system_prompt"] = str(f["system_prompt"]).replace("\x00", "").strip()[:12_000]
        if f.get("prompt_mode") is not None:
            if f["prompt_mode"] not in ("append", "replace"): raise ValueError("prompt_mode must be append or replace")
            a["prompt_mode"] = f["prompt_mode"]
        if a.get("model") and "|" not in a["model"]: raise ValueError("model must look like 'endpoint|model'")
        if a.get("project_folder"):
            p = Path(a["project_folder"]).expanduser()
            if not p.is_absolute() or not p.is_dir(): raise ValueError("The project folder must be an existing folder (full path).")
        if not a.get("name"): raise ValueError("Give the agent a name.")
        a.setdefault("prompt_mode", "append"); a.setdefault("icon", "person.crop.circle"); a.setdefault("description", "")
        a.setdefault("system_prompt", ""); a.setdefault("model", ""); a.setdefault("project_folder", "")
        return a

    def create(self, fields: dict | None = None, *, template: str | None = None) -> dict:
        base = dict(TEMPLATES.get(template or "", {}))
        a = self._clean({**base, **(fields or {})})
        a["id"] = new_id("ag"); a["created"] = time.time(); a["template"] = template or ""
        def f(d):
            if len(d.setdefault("agents", [])) >= MAX_AGENTS: raise ValueError(f"At most {MAX_AGENTS} agents.")
            d["agents"].append(a)
        self.index.update(f)
        (self.root / a["id"]).mkdir(parents=True, exist_ok=True)
        return a

    def update(self, aid: str, fields: dict) -> dict:
        def f(d):
            for i, a in enumerate(d.get("agents", [])):
                if a["id"] == aid:
                    d["agents"][i] = self._clean(fields, a); return d["agents"][i]
            raise KeyError(aid)
        return self.index.update(f)

    def delete(self, aid: str) -> bool:
        if not valid_id(aid): return False
        def f(d):
            n = len(d.get("agents", [])); d["agents"] = [a for a in d.get("agents", []) if a["id"] != aid]; return len(d["agents"]) < n
        ok = self.index.update(f)
        if ok: shutil.rmtree(self.root / aid, ignore_errors=True)
        return ok

    # ---- the agent's persistent chat (same JSON shape as the app's conversations, so search indexes it) ----
    def chat_path(self, aid: str) -> Path:
        if not valid_id(aid): raise KeyError(aid)
        return self.root / "chats" / f"{aid}.json"

    def chat(self, aid: str) -> dict:
        a = self.get(aid)
        if a is None: raise KeyError(aid)
        try: d = json.loads(self.chat_path(aid).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            now = _iso(time.time())
            d = {"id": aid, "title": a["name"], "createdAt": now, "updatedAt": now, "model": a.get("model", ""), "messages": []}
        return d

    def append(self, aid: str, role: str, content: str, model: str = "") -> dict:
        d = self.chat(aid)
        d["messages"].append({"id": str(uuid.uuid4()), "role": role, "content": content[:200_000], "model": model, "createdAt": _iso(time.time())})
        d["messages"] = d["messages"][-MAX_HISTORY:]
        d["updatedAt"] = _iso(time.time()); d["title"] = (self.get(aid) or {}).get("name", d["title"])
        p = self.chat_path(aid); p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8"); tmp.chmod(0o600); tmp.replace(p)
        return d

    def clear_chat(self, aid: str) -> None:
        try: self.chat_path(aid).unlink()
        except FileNotFoundError: pass


def _iso(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
