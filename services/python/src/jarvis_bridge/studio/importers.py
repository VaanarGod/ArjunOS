# SPDX-License-Identifier: MIT
# Adapted from Hermes Agent hermes_cli/setup_agent_import.py (IMPORT_SOURCES: which agents are looked for and where) and the
# described behaviour of its agent-importers plugin (preview first, instructions and memories become memory entries, MCP
# servers and skills come over, secret-looking MCP env vars and headers are stripped and listed, credential files are never
# read). Copyright (c) 2025 Nous Research. The readers themselves are written for ArjunOS.
"""Import settings, memories and skills from other agents: Claude Code, Codex CLI, Cursor, OpenClaw and Hermes Agent.

Always two steps: `preview(source)` lists every item it would bring over (nothing is written), then `apply(source, ids)`
imports only the items the user ticked. Secrets are never imported silently: credential files are never opened, `.env`
files are never read, and an MCP server's secret-looking environment variables and headers are left EMPTY and listed so
the user re-enters them in ArjunOS (where they go to the Keychain). Imported MCP servers start unapproved, imported skills
start as drafts, and every applied import can be reverted.
"""
from __future__ import annotations
import json, re, time, tomllib
from pathlib import Path
from .jsonstore import JsonFile, new_id
from ..security.redact import redact_text

_SECRET_NAME = re.compile(r"(?i)(key|token|secret|password|passwd|auth|cookie|session|credential|bearer|private)")
MAX_MEMORY_ITEMS = 60
MAX_ITEM_CHARS = 400
MAX_FILE = 512 * 1024

SOURCES = {
    "claude-code": {"label": "Claude Code", "dirs": [".claude"]},
    "codex": {"label": "Codex CLI", "dirs": [".codex"]},
    "cursor": {"label": "Cursor", "dirs": [".cursor"]},
    "openclaw": {"label": "OpenClaw", "dirs": [".openclaw", ".clawdbot", ".moltbot"]},
    "hermes": {"label": "Hermes Agent", "dirs": [".hermes"]},
}
NEVER_READ = {"auth.json", ".credentials.json", "credentials.json", ".env", "oauth.json", "token.json", "keys.json"}


def _read(p: Path) -> str:
    if p.name in NEVER_READ: return ""
    try:
        if not p.is_file() or p.stat().st_size > MAX_FILE: return ""
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _json(p: Path):
    try: return json.loads(_read(p) or "null")
    except ValueError: return None


def split_notes(text: str) -> list:
    """Instruction / memory files -> short standalone notes (bullets, '§'-separated Hermes entries, or paragraphs)."""
    text = re.sub(r"^---.*?\n---\n", "", text or "", flags=re.S)
    parts = [p for p in re.split(r"\n\s*§\s*\n|^§\s*$", text, flags=re.M) if p.strip()] if "§" in text else [text]
    notes = []
    for part in parts:
        for block in re.split(r"\n\s*\n", part):
            lines = [l for l in block.strip().splitlines() if l.strip()]
            if len(lines) > 1 and lines[0].lstrip().startswith("#"): lines = lines[1:]          # a heading over a list
            if not lines: continue
            if all(re.match(r"^\s*([-*•]|\d+[.)])\s+", l) for l in lines):
                notes += [re.sub(r"^\s*([-*•]|\d+[.)])\s+", "", l).strip() for l in lines]
            elif not (len(lines) == 1 and lines[0].startswith("#")):
                notes.append(" ".join(l.strip().lstrip("#").strip() for l in lines))
    out = []
    for n in notes:
        n = re.sub(r"\s+", " ", n).strip()
        if 3 <= len(n) and n not in out: out.append(n[:MAX_ITEM_CHARS])
    return out[:MAX_MEMORY_ITEMS]


def clean_mcp(name: str, cfg: dict) -> tuple[dict | None, list]:
    """A copy of one MCP server config with every secret-looking value blanked. Returns (config, names of blanked values)."""
    if not isinstance(cfg, dict) or not ("command" in cfg or "url" in cfg): return None, []
    out = {k: v for k, v in cfg.items() if k in ("command", "args", "url", "env", "headers", "cwd", "type", "transport")}
    if isinstance(out.get("type"), str) and out["type"] in ("http", "streamable-http", "sse") and "url" in out: out.pop("type")
    stripped = []
    for field in ("env", "headers"):
        d = out.get(field)
        if not isinstance(d, dict): out.pop(field, None); continue
        clean = {}
        for k, v in d.items():
            sv = str(v)
            if _SECRET_NAME.search(str(k)) or redact_text(sv) != sv or sv.startswith("${"):
                clean[str(k)] = ""; stripped.append(f"{field}.{k}")
            else:
                clean[str(k)] = sv
        out[field] = clean
    if isinstance(out.get("args"), list):
        args = []
        for a in out["args"]:
            sa = str(a)
            if redact_text(sa) != sa: args.append("REPLACE_ME"); stripped.append("args")
            else: args.append(sa)
        out["args"] = args
    if "url" in out and redact_text(str(out["url"])) != str(out["url"]): return None, ["url (contains a credential)"]
    return out, stripped


class Importer:
    def __init__(self, root: Path, *, memory, skills, mcp, personas, home: Path | None = None, audit=None):
        self.home = Path(home) if home else Path.home()
        self.memory, self.skills, self.mcp, self.personas = memory, skills, mcp, personas
        self.log = JsonFile(Path(root) / "imports.json", {"imports": []})
        self.audit = audit or (lambda **kw: None)

    # ---- detection ----
    def detect(self) -> list:
        out = []
        for sid, s in SOURCES.items():
            found = next((self.home / d for d in s["dirs"] if (self.home / d).is_dir()), None)
            out.append({"id": sid, "label": s["label"], "found": found is not None, "path": str(found) if found else None})
        return out

    def _dir(self, sid: str) -> Path | None:
        if sid not in SOURCES: raise KeyError(sid)
        return next((self.home / d for d in SOURCES[sid]["dirs"] if (self.home / d).is_dir()), None)

    # ---- preview ----
    def preview(self, sid: str) -> dict:
        base = self._dir(sid)
        items: list = []
        if base is None: return {"source": sid, "found": False, "items": [], "notes": [f"No {SOURCES[sid]['label']} setup was found on this Mac."]}
        notes = [f"Never read: credential files ({', '.join(sorted(NEVER_READ))}).",
                 "MCP servers come over unapproved, with secret values left empty for you to fill in; skills come over as drafts."]
        def mem_items(path: Path, label: str):
            for n in split_notes(_read(path)):
                if redact_text(n) != n: notes.append(f"Skipped a line in {label} that looks like a secret."); continue
                items.append({"id": f"mem:{len(items)}", "kind": "memory", "title": n[:120], "detail": f"From {label}", "data": n, "selected": True})
        def skill_items(folder: Path):
            try: files = sorted(folder.glob("**/SKILL.md"))[:100] if folder.is_dir() else []
            except OSError: files = []
            for f in files:
                text = _read(f)
                if not text.strip(): continue
                items.append({"id": f"skill:{len(items)}", "kind": "skill", "title": f.parent.name, "detail": str(f), "data": text, "selected": True})
        def mcp_items(servers: dict, label: str):
            for name, cfg in (servers or {}).items():
                clean, stripped = clean_mcp(str(name), cfg)
                if clean is None:
                    notes.append(f"MCP server {name!r} in {label} was not offered" + (f": {stripped[0]}" if stripped else " (not a server config).")); continue
                det = f"From {label}" + (f". Left empty for you to re-enter: {', '.join(stripped)}" if stripped else "")
                items.append({"id": f"mcp:{len(items)}", "kind": "mcp", "title": str(name), "detail": det, "data": clean, "selected": True, "secrets_stripped": stripped})
        def persona_item(path: Path, label: str):
            text = _read(path).strip()
            if text:
                items.append({"id": f"persona:{len(items)}", "kind": "persona", "title": f"{label} persona ({path.name})",
                              "detail": "Saved as a persona you can switch on in Workspace → Personas", "data": text[:8000], "selected": False})
        if sid == "claude-code":
            mem_items(base / "CLAUDE.md", "~/.claude/CLAUDE.md")
            skill_items(base / "skills")
            cj = _json(self.home / ".claude.json")
            if isinstance(cj, dict): mcp_items(cj.get("mcpServers") or {}, "~/.claude.json")
            st = _json(base / "settings.json")
            if isinstance(st, dict) and st.get("model"): notes.append(f"Claude Code's model setting ({st['model']}) has no ArjunOS equivalent; not imported.")
        elif sid == "codex":
            mem_items(base / "AGENTS.md", "~/.codex/AGENTS.md")
            skill_items(base / "skills")
            try: cfg = tomllib.loads(_read(base / "config.toml") or "")
            except tomllib.TOMLDecodeError: cfg = {}; notes.append("~/.codex/config.toml could not be read.")
            mcp_items(cfg.get("mcp_servers") or {}, "~/.codex/config.toml")
        elif sid == "cursor":
            cj = _json(base / "mcp.json")
            if isinstance(cj, dict): mcp_items(cj.get("mcpServers") or {}, "~/.cursor/mcp.json")
            skill_items(base / "skills")
            notes.append("Cursor keeps its global rules inside the app's own database, which is not read. Project rules are read from your project folder automatically (Settings → System prompt).")
        elif sid == "openclaw":
            ws = base / "workspace"
            mem_items(ws / "USER.md", "OpenClaw USER.md"); mem_items(ws / "MEMORY.md", "OpenClaw MEMORY.md")
            try:
                for f in sorted((ws / "memory").glob("*.md"))[:30]: mem_items(f, f"OpenClaw memory/{f.name}")
            except OSError: pass
            persona_item(ws / "SOUL.md", "OpenClaw")
            skill_items(ws / "skills"); skill_items(base / "skills")
            oc = _json(base / "openclaw.json")
            if isinstance(oc, dict):
                mcp = (oc.get("mcp") or {}).get("servers") if isinstance(oc.get("mcp"), dict) else oc.get("mcpServers")
                if isinstance(mcp, dict): mcp_items(mcp, "openclaw.json")
            notes.append("OpenClaw's API keys and bot tokens are never imported. Add keys again in ArjunOS if you need them.")
        elif sid == "hermes":
            mem_items(base / "memories" / "USER.md", "Hermes USER.md"); mem_items(base / "memories" / "MEMORY.md", "Hermes MEMORY.md")
            persona_item(base / "SOUL.md", "Hermes")
            skill_items(base / "skills")
            notes.append("Hermes keeps MCP servers in config.yaml, which is not imported here; add them in MCP Servers.")
        if len([i for i in items if i["kind"] == "memory"]) >= MAX_MEMORY_ITEMS: notes.append(f"Only the first {MAX_MEMORY_ITEMS} notes are offered.")
        return {"source": sid, "found": True, "path": str(base), "items": items, "notes": notes}

    # ---- apply ----
    async def apply(self, sid: str, ids: list) -> dict:
        prev = self.preview(sid)
        chosen = [i for i in prev["items"] if i["id"] in set(ids)]
        done: list = []; errors: list = []
        for it in chosen:
            try:
                if it["kind"] == "memory":
                    m = self.memory.add(it["data"], category="preference", source="user_confirmed", confirmed=True,
                                        provenance={"via": "import", "source": sid, "from": it["detail"][:200]})
                    done.append({"kind": "memory", "ref": m.id, "title": it["title"]})
                elif it["kind"] == "skill":
                    name = import_skill(self.skills, it["data"], fallback=it["title"])
                    done.append({"kind": "skill", "ref": name, "title": it["title"]})
                elif it["kind"] == "mcp":
                    from ..mcp.manager import normalize_name
                    name = normalize_name(it["title"])
                    if any(e.name == name for e in self.mcp.list_entries()): name = normalize_name(f"{sid}-{it['title']}")
                    await self.mcp.save(name, dict(it["data"]))
                    done.append({"kind": "mcp", "ref": name, "title": it["title"], "secrets_stripped": it.get("secrets_stripped", [])})
                elif it["kind"] == "persona":
                    p = self.personas.save_template(id=None, name=f"Imported from {SOURCES[sid]['label']}", system_prompt=it["data"])
                    done.append({"kind": "persona", "ref": p["id"] if isinstance(p, dict) else str(p), "title": it["title"]})
            except Exception as e:
                errors.append({"title": it["title"], "error": redact_text(str(e))[:300]})
        rec = {"id": new_id("imp"), "source": sid, "at": time.time(), "items": done, "errors": errors, "reverted": False}
        self.log.update(lambda d: d.setdefault("imports", []).append(rec))
        self.audit(actor="user", decision="agent_import", detail={"source": sid, "items": len(done), "errors": len(errors)})
        return rec

    def history(self) -> list:
        return list(reversed(self.log.read().get("imports", [])))[:50]

    async def revert(self, iid: str) -> dict:
        rec = next((r for r in self.log.read().get("imports", []) if r["id"] == iid), None)
        if rec is None: raise KeyError(iid)
        removed = 0
        for it in rec["items"]:
            try:
                if it["kind"] == "memory": removed += bool(self.memory.delete(it["ref"]))
                elif it["kind"] == "skill": removed += bool(self.skills.delete(it["ref"]))
                elif it["kind"] == "mcp": await self.mcp.delete(it["ref"]); removed += 1
                elif it["kind"] == "persona": removed += bool(self.personas.delete(it["ref"]))
            except Exception: pass
        def mark(d):
            for r in d.get("imports", []):
                if r["id"] == iid: r["reverted"] = True
        self.log.update(mark)
        return {"reverted": iid, "removed": removed}


def import_skill(store, markdown: str, *, fallback: str = "skill", source: str = "imported") -> str:
    """Adds one SKILL.md (Hermes / Anthropic / Odysseus style frontmatter) to ArjunOS's skill store as a DRAFT. Returns its name."""
    from ..workspace.learning.skill_format import Skill, slugify
    sk = Skill.from_markdown(markdown)
    sk.name = slugify(sk.name or fallback, fallback="skill")
    names = {s["name"] for s in store.load_all()}
    base, i = sk.name, 2
    while sk.name in names: sk.name = f"{base}-{i}"; i += 1
    sk.status, sk.source, sk.path = "draft", source, None
    if not sk.description: sk.description = fallback
    if not sk.procedure and not sk.body_extra: raise ValueError("this SKILL.md has no instructions")
    store._write(sk)
    return sk.name
