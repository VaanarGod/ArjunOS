"""MCP servers as one JSON file each:  <state>/mcp/<name>.json

  stdio:  {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/Users/me/Documents"], "env": {"K": "v"}}
  http :  {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ..."}}
  both :  optional {"enabled": true, "description": "..."}

Safety: nothing launches until the user approves THAT file's exact contents (any edit revokes approval);
tool calls go through the policy gate (approval-required by default); env values are never logged.
"""
from __future__ import annotations
import asyncio, hashlib, json, os, re, tempfile, time
from dataclasses import dataclass, field
from pathlib import Path
from ..security.netguard import NetPolicy
from ..security.policy import ActionRequest, PolicyEngine, Risk, Verdict
from ..security.redact import redact, redact_text
from ..security.untrusted import wrap_untrusted
from ..toolcall.catalog import ToolCatalog
from ..toolcall.spec import ToolSpec
from ..toolcall.trace import ToolTrace
from .bridge import MCPBridge, _RISKY_CMDS, _SENSITIVE_ENV, tool_id
from .secrets import SecretVault, is_ref
from .client import MCPClient, MCPError, ServerSpec, State

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
KNOWN_KEYS = {"command", "args", "env", "cwd", "url", "headers", "enabled", "description", "name", "transport"}


class ConfigError(ValueError): ...


def normalize_name(raw: str) -> str:
    n = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    if not NAME_RE.match(n): raise ConfigError(f"invalid server name {raw!r} (use letters, digits, - and _; max 40 chars)")
    return n


def validate_config(cfg: object) -> dict:
    if not isinstance(cfg, dict): raise ConfigError("a server config must be a JSON object")
    has_cmd, has_url = "command" in cfg, "url" in cfg
    if has_cmd == has_url: raise ConfigError("config needs exactly one of \"command\" (local server) or \"url\" (remote server)")
    if has_cmd:
        if not isinstance(cfg["command"], str) or not cfg["command"].strip(): raise ConfigError("\"command\" must be a non-empty string")
        if not isinstance(cfg.get("args", []), list) or not all(isinstance(a, (str, int, float)) for a in cfg.get("args", [])):
            raise ConfigError("\"args\" must be a list of strings")
    else:
        if not isinstance(cfg["url"], str) or not cfg["url"].startswith(("http://", "https://")): raise ConfigError("\"url\" must start with http:// or https://")
    for k in ("env", "headers"):
        v = cfg.get(k, {})
        if not isinstance(v, dict) or not all(isinstance(x, (str, int, float, bool)) for x in v.values()): raise ConfigError(f"\"{k}\" must be an object of simple values")
    if "enabled" in cfg and not isinstance(cfg["enabled"], bool): raise ConfigError("\"enabled\" must be true or false")
    return cfg


def fingerprint(cfg: dict) -> str:
    run = {k: cfg.get(k) for k in ("command", "args", "env", "cwd", "url", "headers")}
    return hashlib.sha256(json.dumps(run, sort_keys=True, default=str).encode()).hexdigest()


def to_spec(name: str, cfg: dict, *, approved: bool) -> ServerSpec:
    if "command" in cfg:
        return ServerSpec(name=name, transport="stdio", command=cfg["command"], args=[str(a) for a in cfg.get("args", [])],
                          env={k: str(v) for k, v in (cfg.get("env") or {}).items()}, cwd=cfg.get("cwd"),
                          enabled=cfg.get("enabled", True), approved=approved)
    return ServerSpec(name=name, transport="http", url=cfg["url"], headers={k: str(v) for k, v in (cfg.get("headers") or {}).items()},
                      enabled=cfg.get("enabled", True), approved=approved)


def describe(cfg: dict) -> tuple[str, list]:
    warnings: list = []
    if "command" in cfg:
        args = [str(a) for a in cfg.get("args", [])]
        summary = "Runs a local program: " + " ".join([cfg["command"], *args])
        base = cfg["command"].rsplit("/", 1)[-1]
        if base in _RISKY_CMDS: warnings.append(f"launches {base!r}, which can run arbitrary commands")
        if any(a in ("-c", "/c", "-Command") for a in args): warnings.append("passes an inline command string")
        if base in ("npx", "uvx", "pipx", "bunx"): warnings.append(f"downloads and runs a package when it starts (via {base})")
    else:
        summary = f"Connects to a remote server: {cfg['url']}"
        if cfg["url"].startswith("http://"): warnings.append("unencrypted http")
    for n, v in [*(cfg.get("env") or {}).items(), *((f"header {h}", x) for h, x in (cfg.get("headers") or {}).items())]:
        if is_ref(v): continue                                                       # kept in the Keychain, not in this file
        if any(s in n.lower() for s in _SENSITIVE_ENV): warnings.append(f"{n} looks like a credential stored in this file (keep the file private)")
    return summary, warnings


@dataclass
class CallResult:
    """What really happened when a tool was asked for. `executed` is True only when the request reached the MCP server."""
    text: str                    # the server's answer (unfenced), or the reason it did not run
    executed: bool
    ok: bool                     # executed, and the server did not report an error
    status: str                  # done | error | blocked | denied | unavailable | lost


@dataclass
class Entry:
    name: str
    config: dict | None = None
    error: str | None = None             # file could not be read/validated
    summary: str = ""
    warnings: list = field(default_factory=list)
    env_names: list = field(default_factory=list)
    approved: bool = False
    enabled: bool = True


class MCPManager:
    APPROVAL_WAIT = 120.0

    def __init__(self, directory: str | Path, policy: PolicyEngine, *, state_file: str | Path, net_policy: NetPolicy = NetPolicy(),
                 http_transport=None, secrets=None):
        self.dir = Path(directory); self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.vault = SecretVault(secrets) if secrets is not None else None     # credentials live in the Keychain; files keep references
        self.policy, self.net_policy, self.http_transport = policy, net_policy, http_transport
        self.bridge = MCPBridge(policy)
        self._state_file = Path(state_file)
        self._state = self._load_state()
        self.clients: dict[str, MCPClient] = {}
        self._tools: dict[str, list] = {}
        self.trace = ToolTrace()                                  # every step between a model and a tool: see toolcall/trace.py
        self.catalog = ToolCatalog(self._specs, lambda server: self.clients[server].instructions if server in self.clients else "")
        self._manual_off: set = set()                             # servers the user disconnected on purpose: never reconnected behind their back
        self._retry: dict = {}                                    # server -> {"delay": s, "next": monotonic time, "attempts": n}
        self._locks: dict = {}
        self._supervisor: asyncio.Task | None = None
        self._bg: set = set()

    # ---------------- persistence ----------------
    def _load_state(self) -> dict:
        try: s = json.loads(self._state_file.read_text()); return {"approved": dict(s.get("approved", {})), "trusted": list(s.get("trusted", []))}
        except Exception: return {"approved": {}, "trusted": []}

    def _save_state(self):
        self._atomic(self._state_file, json.dumps(self._state, indent=2))

    @staticmethod
    def _atomic(path: Path, text: str):
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        with os.fdopen(fd, "w") as f: f.write(text)
        os.chmod(tmp, 0o600); os.replace(tmp, path)       # may hold credentials: owner-only

    def _path(self, name: str) -> Path:
        return self.dir / f"{normalize_name(name)}.json"

    # ---------------- files ----------------
    def list_entries(self) -> list:
        out = []
        for p in sorted(self.dir.glob("*.json")):
            name = p.stem
            if not NAME_RE.match(name): out.append(Entry(name, error="file name must be lowercase letters, digits, - or _")); continue
            try:
                cfg = validate_config(json.loads(p.read_text()))
                summary, warns = describe(cfg)
                out.append(Entry(name, cfg, None, summary, warns, [*(cfg.get("env") or {}), *(f"header:{h}" for h in (cfg.get("headers") or {}))],
                                 self._state["approved"].get(name) == fingerprint(cfg), cfg.get("enabled", True)))
            except (ConfigError, json.JSONDecodeError, OSError) as e:
                out.append(Entry(name, error=f"{type(e).__name__}: {e}"))
        return out

    def get_entry(self, name: str) -> Entry:
        e = next((x for x in self.list_entries() if x.name == normalize_name(name)), None)
        if e is None: raise KeyError(name)
        return e

    async def save(self, name: str, cfg: dict) -> Entry:
        name = normalize_name(name); validate_config(cfg)
        if isinstance(cfg.get("name"), str) and normalize_name(cfg["name"]) != name: raise ConfigError("\"name\" inside the file must match the file name")
        old = self._read_raw(name)
        disk = cfg
        if self.vault is not None:                                                # credentials go to the Keychain; the file keeps references
            plain_new = self.vault.resolve(cfg)
            plain_old = self.vault.resolve(old) if old is not None else None
            try: disk, _moved = self.vault.externalize(name, plain_new)
            except OSError as e: raise ConfigError(str(e)) from e
            was_approved = old is not None and self._state["approved"].get(name) == fingerprint(old)
            self._atomic(self._path(name), json.dumps(disk, indent=2) + "\n")
            self.vault.forget(self.vault.refs(old) - self.vault.refs(disk))       # secrets this file no longer uses
            if old is not None and fingerprint(plain_old) != fingerprint(plain_new):   # what runs changed (a command, or a secret's value)
                self._state["approved"].pop(name, None); self._save_state(); await self._drop(name)
            elif was_approved and fingerprint(old) != fingerprint(disk):             # same values, now stored as references: keep the approval
                self._state["approved"][name] = fingerprint(disk); self._save_state()
            return self.get_entry(name)
        self._atomic(self._path(name), json.dumps(cfg, indent=2) + "\n")
        if old is not None and fingerprint(old) != fingerprint(cfg):          # edited what runs => approval revoked
            self._state["approved"].pop(name, None); self._save_state()
            await self._drop(name)                                                # torn down because what runs changed: this is not the user switching it off
        return self.get_entry(name)

    def migrate_secrets(self, *, backup_root: Path | None = None) -> dict:
        """Move credentials that are still written in server files into the Keychain. Each file that changes is first copied
        (owner-only) to <backup_root>/mcp-backup-<time>/ so nothing is lost if the Keychain ever misbehaves. Approvals are kept."""
        if self.vault is None: return {"moved": 0, "files": 0, "backup": None}
        import shutil, time as _t
        moved = files = 0; backup = None
        for p in sorted(self.dir.glob("*.json")):
            try: cfg = validate_config(json.loads(p.read_text()))
            except Exception: continue
            if not NAME_RE.match(p.stem) or self.vault.plaintext_count(cfg) == 0: continue
            if backup is None:
                backup = (backup_root or self.dir.parent) / f"mcp-backup-{_t.strftime('%Y%m%d-%H%M%S')}"
                backup.mkdir(parents=True, exist_ok=True, mode=0o700); os.chmod(backup, 0o700)
            dst = backup / p.name; shutil.copy2(p, dst); os.chmod(dst, 0o600)
            name = p.stem
            approved = self._state["approved"].get(name) == fingerprint(cfg)
            try: disk, n = self.vault.externalize(name, cfg)
            except OSError: continue                                               # the Keychain refused: leave this file as it was
            self._atomic(p, json.dumps(disk, indent=2) + "\n")
            if approved: self._state["approved"][name] = fingerprint(disk); self._save_state()
            moved += n; files += 1
        return {"moved": moved, "files": files, "backup": str(backup) if backup else None}

    def _read_raw(self, name: str) -> dict | None:
        try: return json.loads(self._path(name).read_text())
        except Exception: return None

    async def import_text(self, text: str, *, name: str | None = None, overwrite: bool = False) -> list:
        """Accepts one server object (needs `name`), a {"mcpServers": {...}} block (many), or {"name": {...}} maps."""
        try: data = json.loads(text)
        except json.JSONDecodeError as e: raise ConfigError(f"not valid JSON: {e}")
        if not isinstance(data, dict): raise ConfigError("expected a JSON object")
        if isinstance(data.get("mcpServers"), dict): items = data["mcpServers"]
        elif "command" in data or "url" in data:
            if not name: raise ConfigError("a single server config needs a name")
            items = {name: data}
        elif data and all(isinstance(v, dict) and ("command" in v or "url" in v) for v in data.values()): items = data
        else: raise ConfigError("no MCP server found: expected {\"command\": ...}, {\"url\": ...} or {\"mcpServers\": {...}}")
        created = []
        for raw, cfg in items.items():
            n = normalize_name(raw); validate_config(cfg)
            if self._path(n).exists() and not overwrite: raise ConfigError(f"a server named {n!r} already exists")
            created.append((n, cfg))
        for n, cfg in created: await self.save(n, cfg)
        return [n for n, _ in created]

    async def delete(self, name: str):
        n = normalize_name(name); await self.disconnect(n)
        if self.vault is not None: self.vault.forget(self.vault.refs(self._read_raw(n)))
        try: self._path(n).unlink()
        except FileNotFoundError: raise KeyError(n)
        self._state["approved"].pop(n, None)
        self._state["trusted"] = [t for t in self._state["trusted"] if not t.startswith(n + "/")]; self._save_state()

    # ---------------- approval & connection ----------------
    def approve(self, name: str) -> Entry:
        e = self.get_entry(name)
        if e.error or e.config is None: raise ConfigError(f"fix the file first: {e.error}")
        self._state["approved"][e.name] = fingerprint(e.config); self._save_state()
        self._manual_off.discard(e.name)                                          # approving means they want it running: the supervisor may now keep it connected
        return self.get_entry(name)

    INIT_TIMEOUT_STDIO = 60.0        # `npx -y` and `uvx` may download the server on first start

    def _lock(self, name: str) -> asyncio.Lock:
        return self._locks.setdefault(name, asyncio.Lock())

    async def connect(self, name: str) -> MCPClient:
        e = self.get_entry(name)
        if e.error or e.config is None: raise ConfigError(f"fix the file first: {e.error}")
        if not e.enabled: raise MCPError("server is disabled (\"enabled\": false)")
        if not e.approved: raise MCPError("not approved: review what this server runs, then approve it")
        self._manual_off.discard(e.name)
        async with self._lock(e.name):
            await self._drop(e.name)
            run_cfg = e.config
            if self.vault is not None:
                try: run_cfg = self.vault.resolve(e.config, strict=True)
                except KeyError as k: raise MCPError(f"the secret {k.args[0]} for this server is missing from the Keychain: enter it again in the server's settings")
            spec = to_spec(e.name, run_cfg, approved=True)
            c = MCPClient(spec, net_policy=self.net_policy, http_transport=self.http_transport, init_timeout=self.INIT_TIMEOUT_STDIO if spec.transport == "stdio" else 15.0,
                          on_notification=lambda method, params, _n=e.name: self._on_notification(_n, method, params))
            self.clients[e.name] = c
            try:
                await c.connect()
                self._tools[e.name] = await self.bridge.attach(c)
            except Exception as ex:
                self._tools.pop(e.name, None)                              # client stays registered so its error is visible
                self.trace.log("server_failed", "", server=e.name, error=redact_text(str(ex))[:300])
                raise
            for t in self._tools[e.name]:
                if f"{e.name}/{t['name']}" in self._state["trusted"]: self._apply_trust(e.name, t["name"])
            self._retry.pop(e.name, None)
            specs = [x for x in (ToolSpec.from_mcp(e.name, t) for t in self._tools[e.name]) if x]
            self.trace.log("server_connected", "", server=e.name, info=c.server_info, tools=len(specs), instructions_chars=len(c.instructions))
            self.trace.log("tools_discovered", "", server=e.name, tools=[{"name": x.name, "description_chars": len(x.description), "schema_chars": len(json.dumps(x.input_schema)), "schema_hash": x.schema_hash,
                                                                         "read_only": x.read_only} for x in specs])
            return c

    async def _drop(self, n: str):
        c = self.clients.pop(n, None); self._tools.pop(n, None); self.bridge.clients.pop(n, None)
        if c: await c.close()

    async def disconnect(self, name: str):
        n = normalize_name(name); self._manual_off.add(n)             # the user's choice: the supervisor leaves it alone until they connect it again
        await self._drop(n)

    # ---------------- tool list changes, reconnection ----------------
    def _specs(self) -> list:
        out = []
        for n, tools in sorted(self._tools.items()):
            c = self.clients.get(n)
            if c is not None and c.state is State.READY:
                out += [x for x in (ToolSpec.from_mcp(n, t) for t in tools) if x]
        return out

    def _on_notification(self, server: str, method: str, params: dict):
        if method == "notifications/tools/list_changed":
            t = asyncio.get_running_loop().create_task(self.refresh_tools(server)); self._bg.add(t); t.add_done_callback(self._bg.discard)

    async def refresh_tools(self, server: str):
        """The server said its tool list changed: read it again, keep the user's trust choices, record what was added or removed."""
        c = self.clients.get(server)
        if c is None or c.state is not State.READY: return
        try: new = await c.list_tools()
        except Exception as ex:
            self.trace.log("tools_refresh_failed", "", server=server, error=redact_text(str(ex))[:200]); return
        old = {t["name"] for t in self._tools.get(server, [])}
        self._tools[server] = new
        for t in new:
            tid = tool_id(server, t["name"])
            if tid not in self.policy._registry: self.policy.register_tool(tid, Risk.APPROVAL_REQUIRED)
            if f"{server}/{t['name']}" in self._state["trusted"]: self._apply_trust(server, t["name"])
        names = {t["name"] for t in new}
        self.trace.log("tools_changed", "", server=server, added=sorted(names - old), removed=sorted(old - names), total=len(names))

    async def ensure_ready(self, name: str) -> bool:
        """Make sure a configured, approved server is connected, reconnecting it if it died. True when it can take a request now."""
        c = self.clients.get(name)
        if c is not None and c.alive: return True
        try: e = self.get_entry(name)
        except KeyError: return False
        if e.config is None or not e.approved or not e.enabled or name in self._manual_off: return False
        self.trace.log("server_reconnecting", "", server=name, was=c.state.value if c else "none")
        try: await self.connect(name); return True
        except Exception: return False

    def start_supervisor(self, interval: float = 15.0):
        """Keeps approved servers connected: tries again with growing pauses (5 s up to 5 min) when one is down or never came up."""
        if self._supervisor is None or self._supervisor.done():
            self._supervisor = asyncio.get_running_loop().create_task(self._supervise(interval))

    async def _supervise(self, interval: float):
        while True:
            try:
                for e in self.list_entries():
                    if e.config is None or not e.approved or not e.enabled or e.name in self._manual_off: continue
                    c = self.clients.get(e.name)
                    if c is not None and c.alive: continue
                    r = self._retry.setdefault(e.name, {"delay": 5.0, "next": 0.0, "attempts": 0})
                    if time.monotonic() < r["next"]: continue
                    r["attempts"] += 1
                    try: await self.connect(e.name)
                    except Exception: r["next"] = time.monotonic() + r["delay"]; r["delay"] = min(r["delay"] * 2, 300.0)
            except asyncio.CancelledError: raise
            except Exception as ex: self.trace.log("supervisor_error", "", error=redact_text(f"{type(ex).__name__}: {ex}")[:200])      # never silent, never fatal
            await asyncio.sleep(interval)

    async def stop_supervisor(self):
        t, self._supervisor = self._supervisor, None
        if t:
            t.cancel()
            try: await t
            except BaseException: pass

    async def close(self):
        await self.stop_supervisor()
        for n in list(self.clients): await self._drop(n)

    def _apply_trust(self, server: str, tool: str):
        tid = tool_id(server, tool); self.policy.register_tool(tid, Risk.MONITORED); self.policy.grant_standing(tid, "jarvis")

    def trust_tool(self, server: str, tool: str):
        self._apply_trust(server, tool); key = f"{server}/{tool}"
        if key not in self._state["trusted"]: self._state["trusted"].append(key); self._save_state()

    def untrust_tool(self, server: str, tool: str):
        tid = tool_id(server, tool); self.policy.revoke_grant(tid, "jarvis"); self.policy.register_tool(tid, Risk.APPROVAL_REQUIRED)
        self._state["trusted"] = [t for t in self._state["trusted"] if t != f"{server}/{tool}"]; self._save_state()

    def status(self) -> list:
        out = []
        for e in self.list_entries():
            c = self.clients.get(e.name)
            raw = None
            try: raw = self._path(e.name).read_text()
            except OSError: pass
            out.append({"name": e.name, "error": e.error, "config": e.config, "config_text": raw, "summary": e.summary, "warnings": e.warnings,
                        "env_names": e.env_names, "approved": e.approved, "enabled": e.enabled,
                        "keychain_secrets": sum(1 for k in ("env", "headers") for v in ((e.config or {}).get(k) or {}).values() if is_ref(v)),
                        "state": c.state.value if c else "disconnected", "connection_error": c.last_error if c else None,
                        "server": c.server_info if c else {}, "advertised": sorted(c.capabilities) if c else [], "instructions": (c.instructions if c else ""),
                        "alive": bool(c and c.alive), "retry": self._retry.get(e.name),
                        "tools": [{"name": t["name"], "description": redact_text(str(t.get("description", "")))[:300],
                                   "trusted": f"{e.name}/{t['name']}" in self._state["trusted"]} for t in self._tools.get(e.name, [])],
                        "log_tail": list(c.logs)[-10:] if c else []})
        return out

    # ---------------- model-facing runner (McpRunner protocol) ----------------
    def describe(self) -> str | None:
        lines = []
        for n, tools in sorted(self._tools.items()):
            if n in self.clients and self.clients[n].state is State.READY:
                for t in tools: lines.append(f"- {n}.{t['name']}: {redact_text(str(t.get('description', '')))[:160]}")
        return "\n".join(lines) or None

    async def call(self, qualified: str, args: dict, emit) -> str:
        """The simple form (McpRunner): the model-facing text only. The text is fenced as untrusted data."""
        r = await self.call_ex(qualified, args, emit)
        if r.executed and r.ok or (r.executed and r.status == "error"): return wrap_untrusted(qualified, r.text)
        return r.text

    async def call_ex(self, qualified: str, args: dict, emit) -> CallResult:
        server, _, tool = qualified.partition(".")
        base = {"name": qualified, "args": redact(args)}
        if not tool or server not in self.clients:
            emit({"tool": {**base, "status": "error", "error": "no such connected tool"}}); return CallResult(f"Unknown or disconnected tool {qualified!r}.", False, False, "unavailable")
        if not self.clients[server].alive and not await self.ensure_ready(server):       # nothing has been sent yet, so reconnecting first is always safe
            emit({"tool": {**base, "status": "error", "error": "server is not connected"}})
            return CallResult(f"The {server} server is not connected and could not be reconnected.", False, False, "unavailable")
        emit({"tool": {**base, "status": "running"}})
        r = await self.bridge.invoke(server, tool, args, actor="agent", agent_id="jarvis")
        if r.decision.verdict is Verdict.NEEDS_APPROVAL:
            aid = r.decision.approval_id
            emit({"approval": {"id": aid, "tool": qualified, "args": redact(args)}})
            emit({"tool": {**base, "status": "waiting_approval"}})
            deadline = time.monotonic() + self.APPROVAL_WAIT
            while time.monotonic() < deadline:
                st = self.policy._pending[aid].status
                if st != "pending": break
                await asyncio.sleep(0.1)
            st = self.policy._pending[aid].status
            if st == "approved":
                r = await self.bridge.invoke(server, tool, args, actor="agent", agent_id="jarvis", approval_id=aid)
            else:
                msg = "The user denied this tool call." if st == "denied" else "The user did not respond to the approval request in time."
                emit({"tool": {**base, "status": "error", "error": msg}}); return CallResult(msg + " Do not retry; explain this to the user.", False, False, "denied")
        if not r.decision.allowed:
            emit({"tool": {**base, "status": "error", "error": r.decision.reason}}); return CallResult(f"Blocked by policy: {r.decision.reason}.", False, False, "blocked")
        if r.lost:                                                                         # the connection failed during the call
            spec = next((x for x in (ToolSpec.from_mcp(server, t) for t in self._tools.get(server, [])) if x and x.qualified == qualified), None)    # not _specs(): a dead server is not "ready"
            if r.lost == "closed" and spec is not None and spec.read_only and await self.ensure_ready(server):
                self.trace.log("call_retried_after_reconnect", "", name=qualified, reason="connection lost during a read-only call")
                again = await self.bridge.invoke(server, tool, args, actor="agent", agent_id="jarvis")
                if again.decision.allowed: r = again                                   # only when policy lets it through without asking the user a second time
            if r.lost:
                why = "The connection to the server was lost during the call, so it may or may not have run." if r.lost == "closed" else "The server did not answer in time, so the call may still be running."
                emit({"tool": {**base, "status": "error", "error": why}}); return CallResult(why, True, False, "lost")
        emit({"tool": {**base, "status": "error" if r.is_error else "done"}})
        return CallResult(r.plain, True, not r.is_error, "error" if r.is_error else "done")
