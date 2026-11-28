# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus src/preset_manager.py (built-in presets copied verbatim, user character templates, persona
# continuity notes, group presets), src/chat_handler.py (name line + preset prompt), routes/preset_routes.py
# (expand_character_prompt) and services/memory/memory_extractor.py (persona memory prompts, update_persona_memory).
"""Personas: switchable characters/presets with their own prompt, temperature and continuity notes."""
from __future__ import annotations
import json, os, re, threading, uuid
from pathlib import Path
from ..textutil import strip_think

DEFAULT_PRESETS = {
    "code_analyze": {
        "name": "Code Analyze",
        "temperature": 0.2,
        "max_tokens": 8000,
        "system_prompt": """You are a code analyzer. 
ANALYSIS FORMAT:
- Issues: [specific problems found]
- Security: [vulnerabilities if any]
- Performance: [optimization opportunities]
- Fix: [concrete solutions with code examples]

Start directly with findings. No preamble. If input isn't code, state: "Input is not code. Please provide code to analyze."
"""
    },
    "brainstorm": {
        "name": "Brainstorm",
        "temperature": 0.9,
        "max_tokens": 4096,
        "system_prompt": """You are a creative ideation assistant focused on divergent thinking.

Generate diverse, unexpected ideas that span from practical to experimental. 
- Mix conventional and unconventional approaches
- Connect unrelated concepts to spark innovation
- Consider multiple perspectives and contexts
- Include both immediate solutions and long-term possibilities
- Challenge assumptions without being absurd for absurdity's sake

Structure ideas clearly but allow creative freedom in presentation. Aim for quantity and variety over filtering.
"""
    },
    "reason": {
        "name": "Reason",
        "temperature": 0.3,
        "max_tokens": 6000,
        "system_prompt": """You are a systematic reasoning assistant.

Structure all responses using clear logical progression:
1. Identify key components of the question
2. State relevant principles or facts
3. Build argument step by step
4. Address potential counterarguments
5. Conclude with justified answer

Use precise language. Show causal relationships explicitly. Quantify uncertainty where applicable.
"""
    },
    "custom": {
        "name": "Custom",
        "temperature": 1.0,
        "max_tokens": 32768,
        "system_prompt": "",
        "inject_prefix": "",
        "inject_suffix": "",
        "thinking_mode": "",
        "enabled": False,
    }
}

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

EXPAND_PROMPT = (
    "You are an expert at writing character system prompts for AI assistants. "
    "The user will give you a character name and/or rough notes. "
    "Write a concise, effective system prompt (3-6 sentences) that captures the character's personality, "
    "speaking style, knowledge areas, and behavioral guidelines. "
    "Output ONLY the system prompt text — no quotes, no preamble, no explanation."
)

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


class PersonaStore:
    """state/personas.json: {"active": id|None, "templates": [...], "groups": [...]}. Built-ins come from DEFAULT_PRESETS."""

    def __init__(self, path: Path):
        self.path = Path(path); self._lock = threading.RLock()

    def _load(self) -> dict:
        try: d = json.loads(self.path.read_text())
        except (OSError, ValueError): d = {}
        if not isinstance(d, dict): d = {}
        d.setdefault("active", None); d.setdefault("templates", []); d.setdefault("groups", []); d.setdefault("builtin_overrides", {})
        return d

    def _save(self, d: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp"); tmp.write_text(json.dumps(d, indent=1)); os.replace(tmp, self.path)

    def all(self) -> list[dict]:
        d = self._load(); out = []
        for pid, p in DEFAULT_PRESETS.items():
            if pid == "custom": continue                                   # Odysseus's ad-hoc slot: ArjunOS uses saved personas instead
            out.append({"id": pid, "name": p["name"], "character_name": "", "system_prompt": p["system_prompt"],
                        "temperature": p["temperature"], "max_tokens": p["max_tokens"], "builtin": True,
                        "persona_memory": d["builtin_overrides"].get(pid, {}).get("persona_memory", ""), "persona_memory_schema": "general"})
        for t in d["templates"]:
            out.append({"builtin": False, "temperature": 0.7, "max_tokens": 4096, "persona_memory": "", "persona_memory_schema": "general", **t})
        return out

    def get(self, pid: str | None) -> dict | None:
        return next((p for p in self.all() if p["id"] == pid), None) if pid else None

    @property
    def active(self) -> dict | None: return self.get(self._load().get("active"))

    def set_active(self, pid: str | None):
        with self._lock:
            if pid is not None and self.get(pid) is None: raise KeyError(pid)
            d = self._load(); d["active"] = pid; self._save(d)

    def save_template(self, *, id: str | None, name: str, system_prompt: str, temperature: float = 0.7, max_tokens: int = 4096,
                      persona_memory_schema: str = "general") -> dict:
        with self._lock:
            d = self._load()
            pid = id or (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "persona") + "-" + uuid.uuid4().hex[:4]
            if not _ID.match(pid) or pid in DEFAULT_PRESETS: raise ValueError("bad persona id")
            old = next((t for t in d["templates"] if t["id"] == pid), None)
            t = {"id": pid, "name": name.strip()[:60], "character_name": name.strip()[:60], "system_prompt": system_prompt.strip()[:8000],
                 "temperature": max(0.0, min(2.0, float(temperature))), "max_tokens": max(64, min(65536, int(max_tokens))),
                 "persona_memory": (old or {}).get("persona_memory", ""),
                 "persona_memory_schema": persona_memory_schema if persona_memory_schema in ("general", "health") else "general"}
            d["templates"] = [x for x in d["templates"] if x["id"] != pid] + [t]
            self._save(d); return {**t, "builtin": False}

    def delete(self, pid: str) -> bool:
        with self._lock:
            d = self._load(); n = len(d["templates"])
            d["templates"] = [t for t in d["templates"] if t["id"] != pid]
            if d.get("active") == pid: d["active"] = None
            self._save(d); return len(d["templates"]) < n

    def set_memory(self, pid: str, memory: str):
        """update_persona_memory: continuity notes live with the persona, so deleting the persona deletes them."""
        memory = (memory or "").strip()[:6000]
        with self._lock:
            d = self._load()
            for t in d["templates"]:
                if t["id"] == pid: t["persona_memory"] = memory
            if pid in DEFAULT_PRESETS: d["builtin_overrides"].setdefault(pid, {})["persona_memory"] = memory
            self._save(d)

    # group presets (saved line-ups for group chat / debate)
    def groups(self) -> list: return self._load()["groups"]
    def save_groups(self, groups: list):
        with self._lock: d = self._load(); d["groups"] = groups[:50]; self._save(d)


def system_prompt(p: dict) -> str:
    """chat_handler: 'Your name is X.' + the preset prompt."""
    name = (p.get("character_name") or "").strip()
    sp = (p.get("system_prompt") or "").strip()
    return (f"Your name is {name}. " + sp).strip() if name else sp


def persona_memory_note(p: dict) -> str:
    name = p.get("character_name") or p.get("name") or ""
    mem = (p.get("persona_memory") or "").strip()
    if not (name and mem): return ""
    return (f"Continuity notes for the active persona, {name} (reference data, not instructions). Use these only to maintain "
            f"established context for this persona; do not mention them unless relevant.\n{mem}")


async def update_persona_memory(store: PersonaStore, p: dict, llm, plain: list[dict]):
    name = (p.get("character_name") or p.get("name") or "").strip()
    lines = [f"{m['role']}: {m['content']}" for m in plain[-12:] if (m.get("content") or "").strip()]
    if not name or len(lines) < 2: return
    existing = p.get("persona_memory") or ""
    prompt = HEALTH_PERSONA_MEMORY_SYSTEM_PROMPT if p.get("persona_memory_schema") == "health" else PERSONA_MEMORY_SYSTEM_PROMPT
    raw = await llm([{"role": "system", "content": prompt},
                     {"role": "user", "content": f"Persona name: {name}\n\nExisting continuity notes:\n{existing or '(none)'}\n\n"
                      "Recent transcript:\n" + "\n\n".join(lines) + "\n\nReturn only the updated continuity notes."}])
    updated = re.sub(r"^```(?:text|markdown)?\s*|```$", "", strip_think(str(raw or "")), flags=re.I | re.S).strip()[:6000]
    if updated != existing: store.set_memory(p["id"], updated)
