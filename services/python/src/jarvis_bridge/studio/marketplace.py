# SPDX-License-Identifier: Apache-2.0
# Catalog format adapted from Dodaios dodaios/marketplace/community_source.py (CommunityIndex: plugins with plugin_json /
# mcp_json, skills with an inline skill_md or an https raw_url, agent templates; unknown fields tolerated; skill names
# validated because they become folder names) and dodaios/marketplace/community_install.py. Apache-2.0, see NOTICE.
"""Marketplace: install community agents, skills and plugins from a catalog, a Git URL or a local folder.

Off by default: the catalog is fetched only after the user allows it (and never in offline mode). Every install is a preview
first (exactly what will be added, with the full text of each skill and agent prompt and every MCP command line), then an
explicit approval. Skills land as DRAFTS in the existing SKILL.md store, agents as specialists, plugins as MCP server files
that still need their own approval in MCP Servers before anything runs. Every install can be uninstalled.
"""
from __future__ import annotations
import asyncio, json, os, re, shutil, tempfile, time
from pathlib import Path
from urllib.parse import urlparse
from .jsonstore import JsonFile, new_id
from .importers import clean_mcp, import_skill
from ..security.redact import redact_text

DEFAULT_CATALOG = "https://dodaios.github.io/marketplace/index.json"
SKILL_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,62}[a-z0-9])?$")
MAX_INDEX_BYTES = 8 * 2**20
MAX_SKILL_BYTES = 256 * 1024
MAX_FILES = 400


class MarketError(ValueError):
    pass


def parse_index(data: dict) -> dict:
    """Tolerant reader of a catalog index. Returns {"items": [...], "revision", "generated_at"}. Bad entries are dropped one by one."""
    items = []
    for p in data.get("plugins") or []:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str): continue
        servers = ((p.get("mcp_json") or {}).get("mcpServers") or {}) if isinstance(p.get("mcp_json"), dict) else {}
        pj = p.get("plugin_json") if isinstance(p.get("plugin_json"), dict) else {}
        items.append({"key": f"plugin:{p['name']}", "kind": "plugin", "name": p["name"][:80], "title": str((pj.get("extensions") or {}).get("display_name") or p["name"])[:80],
                      "description": str(pj.get("description") or "")[:500], "publisher": p.get("publisher"), "version": p.get("version"),
                      "source_url": p.get("source_url"), "servers": servers if isinstance(servers, dict) else {},
                      "skills": [s for s in (p.get("skills") or []) if isinstance(s, dict)], "license": pj.get("license")})
    for s in data.get("skills") or []:
        if not isinstance(s, dict) or not SKILL_NAME.fullmatch(str(s.get("name") or "")): continue
        raw = s.get("raw_url")
        if raw is not None and not str(raw).lower().startswith("https://"): raw = None
        items.append({"key": f"skill:{s['name']}", "kind": "skill", "name": s["name"], "title": str(s.get("title") or s["name"])[:80],
                      "description": str(s.get("description") or "")[:500], "publisher": s.get("publisher"), "version": s.get("version"),
                      "source_url": s.get("source_url"), "skill_md": s.get("skill_md") if isinstance(s.get("skill_md"), str) else None, "raw_url": raw})
    for a in data.get("agents") or []:
        if not isinstance(a, dict) or not isinstance(a.get("name"), str): continue
        t = a.get("agent") if isinstance(a.get("agent"), dict) else {}
        items.append({"key": f"agent:{a['name']}", "kind": "agent", "name": a["name"][:80], "title": str(a.get("title") or a["name"])[:80],
                      "description": str(a.get("description") or "")[:500], "publisher": a.get("publisher"), "version": a.get("version"),
                      "source_url": a.get("source_url"), "template": t})
    return {"items": items, "revision": data.get("revision"), "generated_at": data.get("generated_at")}


def _agent_fields(t: dict, fallback: str) -> dict:
    prompt = t.get("system_prompt") or t.get("instructions") or t.get("prompt") or t.get("soul") or ""
    return {"name": str(t.get("name") or t.get("title") or fallback)[:60], "description": str(t.get("description") or "")[:300],
            "system_prompt": str(prompt)[:12_000]}


def scan_folder(root: Path) -> list:
    """Installable things in a cloned repo or local folder: SKILL.md files, agent JSON templates, MCP server files."""
    root = Path(root)
    out = []
    n = 0
    for p in sorted(root.rglob("*")):
        n += 1
        if n > 20_000: break
        if any(part in (".git", "node_modules") for part in p.parts) or not p.is_file() or p.is_symlink(): continue
        try: rel = str(p.relative_to(root))
        except ValueError: continue
        if p.name == "SKILL.md" and p.stat().st_size <= MAX_SKILL_BYTES:
            text = p.read_text(encoding="utf-8", errors="replace")
            out.append({"key": f"skill:{rel}", "kind": "skill", "name": p.parent.name, "title": p.parent.name, "file": rel, "skill_md": text,
                        "description": _frontmatter_value(text, "description")})
        elif p.suffix == ".json" and p.stat().st_size <= MAX_SKILL_BYTES and (p.name in ("mcp.json", ".mcp.json") or p.parent.name == "agents" or p.name == "agent.json"):
            try: d = json.loads(p.read_text(encoding="utf-8"))
            except ValueError: continue
            if not isinstance(d, dict): continue
            if isinstance(d.get("mcpServers"), dict):
                out.append({"key": f"plugin:{rel}", "kind": "plugin", "name": p.parent.name or "plugin", "title": f"MCP servers in {rel}", "file": rel,
                            "servers": d["mcpServers"], "description": ""})
            elif any(k in d for k in ("system_prompt", "instructions", "prompt")):
                f = _agent_fields(d, p.stem)
                out.append({"key": f"agent:{rel}", "kind": "agent", "name": f["name"], "title": f["name"], "file": rel, "template": d, "description": f["description"]})
        if len(out) >= MAX_FILES: break
    return out


def _frontmatter_value(text: str, key: str) -> str:
    m = re.search(rf"^{key}:\s*[|>]?\s*\n?((?:.+\n?)+?)(?:^\w+:|^---)", text, re.M)
    return re.sub(r"\s+", " ", m.group(1)).strip()[:300] if m else ""


class Marketplace:
    def __init__(self, root: Path, *, skills, specialists, mcp, offline: bool, audit=None, fetch=None, git=None):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.state = JsonFile(self.root / "marketplace.json", {"settings": {"catalog_allowed": False, "catalog_url": DEFAULT_CATALOG}, "installs": []})
        self.cache = self.root / "catalog_cache.json"
        self.skills, self.specialists, self.mcp, self.offline = skills, specialists, mcp, offline
        self.audit = audit or (lambda **kw: None)
        self._fetch = fetch or _https_get
        self._git = git or _git_clone

    # ---- settings ----
    def settings(self) -> dict:
        s = self.state.read().get("settings", {})
        return {"catalog_allowed": bool(s.get("catalog_allowed")), "catalog_url": s.get("catalog_url") or DEFAULT_CATALOG, "offline": self.offline}

    def configure(self, *, catalog_allowed: bool | None = None, catalog_url: str | None = None) -> dict:
        if catalog_url is not None and catalog_url and not catalog_url.lower().startswith("https://"): raise MarketError("The catalog address must start with https://")
        def f(d):
            s = d.setdefault("settings", {})
            if catalog_allowed is not None: s["catalog_allowed"] = bool(catalog_allowed)
            if catalog_url is not None: s["catalog_url"] = catalog_url or DEFAULT_CATALOG
        self.state.update(f); return self.settings()

    # ---- catalog ----
    async def catalog(self, *, refresh: bool = False) -> dict:
        s = self.settings()
        cached = None
        try: cached = json.loads(self.cache.read_text(encoding="utf-8"))
        except (OSError, ValueError): pass
        if refresh or cached is None:
            if not s["catalog_allowed"]: return {"allowed": False, "items": [], "note": "Allow the community catalog first."}
            if self.offline: return {"allowed": True, "items": parse_index(cached or {})["items"], "note": "Offline mode is on; showing the saved catalog."}
            body = await self._fetch(s["catalog_url"], MAX_INDEX_BYTES)
            try: data = json.loads(body)
            except ValueError: raise MarketError("The catalog is not valid JSON.")
            if not isinstance(data, dict): raise MarketError("The catalog has an unexpected shape.")
            self.cache.write_text(json.dumps(data), encoding="utf-8"); cached = data
            self.audit(actor="user", decision="marketplace_catalog_fetched", target=urlparse(s["catalog_url"]).hostname)
        idx = parse_index(cached or {})
        installed = {i["key"] for i in self.installs() if not i.get("removed")}
        for it in idx["items"]: it["installed"] = it["key"] in installed
        return {"allowed": s["catalog_allowed"], **idx}

    # ---- preview: exactly what an install adds ----
    async def preview_catalog(self, key: str) -> dict:
        cat = await self.catalog()
        it = next((i for i in cat["items"] if i["key"] == key), None)
        if it is None: raise KeyError(key)
        return {"source": {"type": "catalog", "key": key}, "items": [await self._describe(it, remote=True)]}

    async def preview_git(self, url: str) -> dict:
        u = urlparse(url or "")
        if u.scheme != "https" or not u.hostname: raise MarketError("Use an https:// Git address (for example https://github.com/owner/repo).")
        if self.offline: raise MarketError("Offline mode is on, so nothing can be downloaded.")
        dest = self.root / "sources" / new_id("git")
        await self._git(url, dest)
        self.audit(actor="user", decision="marketplace_git_cloned", target=u.hostname)
        return self._preview_dir(dest, {"type": "git", "url": url, "dir": str(dest)})

    def preview_folder(self, folder: str) -> dict:
        p = Path(folder).expanduser()
        if not p.is_absolute() or not p.is_dir(): raise MarketError("Choose an existing folder.")
        return self._preview_dir(p.resolve(), {"type": "folder", "dir": str(p.resolve())})

    def _preview_dir(self, d: Path, source: dict) -> dict:
        items = [self._describe_sync(i) for i in scan_folder(d)]
        if not items: raise MarketError("No skills (SKILL.md), agent templates (agents/*.json) or MCP servers (mcp.json) were found there.")
        return {"source": source, "items": items}

    async def _describe(self, it: dict, *, remote: bool) -> dict:
        if it["kind"] == "skill" and not it.get("skill_md") and it.get("raw_url") and remote:
            if self.offline: raise MarketError("Offline mode is on.")
            it = {**it, "skill_md": (await self._fetch(it["raw_url"], MAX_SKILL_BYTES)).decode("utf-8", "replace")}
        return self._describe_sync(it)

    def _describe_sync(self, it: dict) -> dict:
        out = {k: it.get(k) for k in ("key", "kind", "name", "title", "description", "publisher", "version", "source_url", "file")}
        if it["kind"] == "skill":
            out["content"] = it.get("skill_md") or ""
            out["will_add"] = [f"Skill “{it['name']}” as a draft (switch it on in Learning → Skills)"]
        elif it["kind"] == "agent":
            f = _agent_fields(it.get("template") or {}, it["name"])
            out["content"] = f["system_prompt"]; out["will_add"] = [f"Specialist agent “{f['name']}”"]
        else:
            servers, warn = {}, []
            for name, cfg in (it.get("servers") or {}).items():
                c, stripped = clean_mcp(name, cfg)
                if c is None: warn.append(f"{name}: not a usable server"); continue
                servers[name] = c
                if stripped: warn.append(f"{name}: left empty for you to fill in: {', '.join(stripped)}")
            out["servers"] = servers
            out["content"] = json.dumps({"mcpServers": servers}, indent=2)
            out["will_add"] = [f"MCP server “{n}”: " + (f"runs {c.get('command')} {' '.join(map(str, c.get('args') or []))}" if c.get("command") else f"connects to {c.get('url')}")
                               + " (needs your approval in MCP Servers before it runs)" for n, c in servers.items()]
            out["warnings"] = warn
            for s in it.get("skills") or []:
                if isinstance(s.get("skill_md"), str): out.setdefault("extra_skills", []).append(s["skill_md"])
        out["_raw"] = it
        return out

    # ---- install (after approval) ----
    async def install(self, preview: dict, keys: list, *, approved: bool) -> dict:
        if not approved: raise MarketError("Installing needs your approval.")
        done, errors = [], []
        for it in preview.get("items", []):
            if it["key"] not in set(keys): continue
            raw = it.get("_raw") or {}
            try:
                created = []
                if it["kind"] == "skill":
                    created.append({"kind": "skill", "ref": import_skill(self.skills, it.get("content") or "", fallback=it["name"], source="marketplace")})
                elif it["kind"] == "agent":
                    a = self.specialists.create(_agent_fields(raw.get("template") or {}, it["name"]))
                    created.append({"kind": "agent", "ref": a["id"]})
                else:
                    from ..mcp.manager import normalize_name
                    for name, cfg in (it.get("servers") or {}).items():
                        n = normalize_name(name)
                        if any(e.name == n for e in self.mcp.list_entries()): n = normalize_name(f"market-{name}")
                        await self.mcp.save(n, dict(cfg)); created.append({"kind": "mcp", "ref": n})
                    for md in it.get("extra_skills") or []:
                        created.append({"kind": "skill", "ref": import_skill(self.skills, md, fallback=it["name"], source="marketplace")})
                rec = {"id": new_id("inst"), "key": it["key"], "title": it["title"], "kind": it["kind"], "at": time.time(),
                       "source": {k: v for k, v in (preview.get("source") or {}).items() if k != "dir"}, "created": created}
                self.state.update(lambda d: d.setdefault("installs", []).append(rec))
                done.append(rec)
            except Exception as e:
                errors.append({"key": it["key"], "error": redact_text(str(e))[:300]})
        self.audit(actor="user", decision="marketplace_install", detail={"installed": len(done), "errors": len(errors)})
        src = preview.get("source") or {}
        if src.get("type") == "git" and src.get("dir"): shutil.rmtree(src["dir"], ignore_errors=True)
        return {"installed": done, "errors": errors}

    def installs(self) -> list:
        return list(reversed(self.state.read().get("installs", [])))

    async def uninstall(self, iid: str) -> dict:
        rec = next((r for r in self.state.read().get("installs", []) if r["id"] == iid), None)
        if rec is None: raise KeyError(iid)
        for c in rec.get("created", []):
            try:
                if c["kind"] == "skill": self.skills.delete(c["ref"])
                elif c["kind"] == "agent": self.specialists.delete(c["ref"])
                elif c["kind"] == "mcp": await self.mcp.delete(c["ref"])
            except Exception: pass
        def f(d):
            for r in d.get("installs", []):
                if r["id"] == iid: r["removed"] = time.time()
        self.state.update(f)
        return {"uninstalled": iid}


async def _https_get(url: str, limit: int) -> bytes:
    import httpx
    if not url.lower().startswith("https://"): raise MarketError("Only https:// addresses are fetched.")
    async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=5.0), follow_redirects=True, max_redirects=3) as c:
        async with c.stream("GET", url) as r:
            if str(r.url).split(":", 1)[0].lower() != "https": raise MarketError("The catalog redirected away from https.")
            if r.status_code != 200: raise MarketError(f"The catalog answered HTTP {r.status_code}.")
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > limit: raise MarketError("The download is larger than allowed.")
            return bytes(buf)


async def _git_clone(url: str, dest: Path) -> None:
    git = shutil.which("git")
    if not git: raise MarketError("Git is not installed.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin", "GIT_TERMINAL_PROMPT": "0", "HOME": str(dest.parent), "GIT_CONFIG_NOSYSTEM": "1"}
    proc = await asyncio.create_subprocess_exec(git, "-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-c", "core.hooksPath=/dev/null",
                                                "clone", "--depth", "1", "--no-tags", "--single-branch", "--", url, str(dest),
                                                env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try: _, err = await asyncio.wait_for(proc.communicate(), 120)
    except asyncio.TimeoutError:
        proc.kill(); raise MarketError("Cloning took too long and was stopped.")
    if proc.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        raise MarketError("Git could not clone that address: " + redact_text(err.decode("utf-8", "replace"))[-300:])
