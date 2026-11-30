# SPDX-License-Identifier: Apache-2.0
"""Tailscale on the Mac: find it, read its status, open the app when ArjunOS starts, and run a fixed set of commands.

Nothing here takes free-form shell input. Every command is one entry of `COMMANDS` (argv lists, no shell), the user sees the
exact command line before it runs, and the ones that change the system (`up`, `down`, quitting the app) go through the
PolicyEngine as APPROVAL_REQUIRED, so they need a per-action approval. The AI model has no route to any of this.
"""
from __future__ import annotations
import asyncio, json, os, shutil, subprocess, sys, time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from ..security.policy import ActionRequest, Risk, Verdict

APP_PATHS = (Path("/Applications/Tailscale.app"), Path.home() / "Applications/Tailscale.app")
CLI_PATHS = ("/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale")
OUT_LIMIT = 20_000


@dataclass(frozen=True)
class Command:
    id: str
    title: str
    argv: tuple          # "{cli}" is replaced by the Tailscale command-line program; "{peer}" by a validated peer name
    changes_system: bool
    needs_cli: bool = True
    needs_app: bool = False
    timeout: float = 20


COMMANDS: tuple = (
    Command("status", "Show status", ("{cli}", "status"), False),
    Command("ip", "Show this Mac's Tailscale addresses", ("{cli}", "ip"), False),
    Command("netcheck", "Check the network (DERP, UDP, latency)", ("{cli}", "netcheck"), False, timeout=40),
    Command("version", "Show the version", ("{cli}", "version"), False),
    Command("ping", "Ping a device on your tailnet", ("{cli}", "ping", "--c", "3", "{peer}"), False, timeout=30),
    Command("open_app", "Open the Tailscale app", ("/usr/bin/open", "-g", "-a", "Tailscale"), False, needs_cli=False, needs_app=True),
    Command("up", "Connect (tailscale up)", ("{cli}", "up"), True, timeout=60),
    Command("down", "Disconnect (tailscale down)", ("{cli}", "down"), True),
    Command("quit_app", "Quit the Tailscale app", ("/usr/bin/osascript", "-e", 'quit app "Tailscale"'), True, needs_cli=False, needs_app=True),
)
BY_ID = {c.id: c for c in COMMANDS}


def _run_default(argv: list, timeout: float) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired: return 124, f"Timed out after {int(timeout)} s."
    except OSError as e: return 127, str(e)


class Tailscale:
    def __init__(self, state_dir: Path, policy=None, *, audit: Optional[Callable] = None, run=_run_default, which=shutil.which,
                 app_paths=APP_PATHS, cli_paths=CLI_PATHS, platform: str = sys.platform):
        self.path = Path(state_dir) / "tailscale.json"
        self.policy, self._audit, self._run, self._which = policy, audit, run, which
        self.app_paths, self.cli_paths, self.platform = app_paths, cli_paths, platform
        try: self.cfg = json.loads(self.path.read_text())
        except (OSError, ValueError): self.cfg = {}
        self._start_lock = asyncio.Lock()
        self.last_autostart: dict | None = None
        if policy is not None:
            for c in COMMANDS:
                policy.register_tool(f"tailscale:{c.id}", Risk.APPROVAL_REQUIRED if c.changes_system else Risk.SAFE)

    # ---- settings ----
    @property
    def autostart(self) -> bool: return bool(self.cfg.get("autostart", True))       # the user asked for this; skipped when not installed

    def configure(self, autostart: bool) -> dict:
        self.cfg["autostart"] = bool(autostart)
        tmp = self.path.with_suffix(".tmp"); tmp.write_text(json.dumps(self.cfg)); os.replace(tmp, self.path)
        return self.status_sync()

    # ---- detection ----
    def app_path(self) -> Path | None: return next((p for p in self.app_paths if p.exists()), None)

    def cli(self) -> str | None:
        found = self._which("tailscale")
        if found: return found
        return next((p for p in self.cli_paths if Path(p).exists() and os.access(p, os.X_OK)), None)

    def app_running(self) -> bool:
        code, out = self._run(["/usr/bin/pgrep", "-x", "Tailscale"], 5)
        if code == 0 and out.strip(): return True
        code, out = self._run(["/usr/bin/pgrep", "-x", "tailscaled"], 5)               # Homebrew / open-source daemon
        return code == 0 and bool(out.strip())

    def status_sync(self) -> dict:
        if self.platform != "darwin":
            return {"installed": False, "running": False, "state": "unsupported", "detail": "Tailscale controls are for macOS.", "autostart": self.autostart}
        app, cli = self.app_path(), self.cli()
        out = {"installed": bool(app or cli), "app": str(app) if app else None, "cli": cli, "autostart": self.autostart,
               "running": False, "state": "not_installed", "backend_state": None, "online": False, "ips": [], "dns_name": None,
               "tailnet": None, "peers": [], "health": [], "last_autostart": self.last_autostart, "checked_at": time.time()}
        if not out["installed"]:
            out["detail"] = "Tailscale isn't installed. Get it from tailscale.com/download or the Mac App Store."; return out
        out["running"] = self.app_running()
        if not cli:
            out["state"] = "running" if out["running"] else "stopped"
            out["detail"] = "Tailscale is installed but its command-line program wasn't found, so only basic status is shown."; return out
        code, text = self._run([cli, "status", "--json"], 10)
        try: j = json.JSONDecoder().raw_decode(text[text.find("{"):])[0] if "{" in text else {}
        except ValueError: j = {}
        if not j:
            out["state"] = "stopped" if not out["running"] else "unknown"
            out["detail"] = (text.strip().splitlines() or ["Tailscale didn't answer."])[-1][:300]; return out
        me = j.get("Self") or {}
        out.update(backend_state=j.get("BackendState"), online=bool(me.get("Online")), ips=list(me.get("TailscaleIPs") or []),
                   dns_name=(me.get("DNSName") or "").rstrip(".") or None, tailnet=(j.get("CurrentTailnet") or {}).get("Name") or j.get("MagicDNSSuffix"),
                   health=[str(h)[:300] for h in (j.get("Health") or [])][:10])
        out["peers"] = sorted(({"name": (p.get("HostName") or "")[:80], "dns_name": (p.get("DNSName") or "").rstrip(".")[:200],
                                "os": (p.get("OS") or "")[:20], "online": bool(p.get("Online")), "ips": list(p.get("TailscaleIPs") or [])[:2]}
                               for p in (j.get("Peer") or {}).values()), key=lambda p: (not p["online"], p["name"].lower()))[:100]
        bs = out["backend_state"]
        out["state"] = {"Running": "connected", "NeedsLogin": "needs_login", "NeedsMachineAuth": "needs_approval",
                        "Stopped": "disconnected", "Starting": "starting"}.get(bs, "unknown")
        out["running"] = out["running"] or bs in ("Running", "Starting", "NeedsLogin", "Stopped")
        out["detail"] = {"connected": "Connected to your tailnet.", "needs_login": "Tailscale needs you to sign in (open the app).",
                         "needs_approval": "This Mac is waiting for approval in the Tailscale admin console.",
                         "disconnected": "Tailscale is off. Use Connect to turn it on.", "starting": "Tailscale is starting…"}.get(out["state"], f"Tailscale says {bs}.")
        return out

    async def status(self) -> dict: return await asyncio.to_thread(self.status_sync)

    # ---- start at launch ----
    async def autostart_now(self) -> dict:
        """Opens the installed Tailscale app in the background if it isn't running. Never starts a second copy."""
        async with self._start_lock:
            if self.platform != "darwin" or not self.autostart:
                self.last_autostart = {"ts": time.time(), "result": "off"}; return self.last_autostart
            if not await asyncio.to_thread(self.app_path):
                self.last_autostart = {"ts": time.time(), "result": "not_installed"}; return self.last_autostart
            if await asyncio.to_thread(self.app_running):
                self.last_autostart = {"ts": time.time(), "result": "already_running"}; return self.last_autostart
            code, text = await asyncio.to_thread(self._run, ["/usr/bin/open", "-g", "-a", "Tailscale"], 15)
            self.last_autostart = {"ts": time.time(), "result": "started" if code == 0 else "failed", "detail": text.strip()[:300]}
            if self._audit: self._audit(decision="tailscale_autostart", detail={"result": self.last_autostart["result"]})
            return self.last_autostart

    # ---- command panel ----
    def catalog(self) -> list:
        cli = self.cli() or "tailscale"
        return [{"id": c.id, "title": c.title, "command": " ".join(self._argv(c, cli, "<device>")), "changes_system": c.changes_system,
                 "needs_peer": "{peer}" in c.argv} for c in COMMANDS]

    @staticmethod
    def _argv(c: Command, cli: str, peer: str = "") -> list:
        return [cli if a == "{cli}" else peer if a == "{peer}" else a for a in c.argv]

    async def run(self, cid: str, *, peer: str = "", approval_id: str | None = None) -> dict:
        c = BY_ID.get(cid)
        if c is None: raise KeyError(cid)
        if self.platform != "darwin": raise ValueError("Tailscale controls are for macOS.")
        cli = self.cli()
        if c.needs_cli and not cli: raise ValueError("Tailscale's command-line program wasn't found. Install Tailscale first.")
        if c.needs_app and not self.app_path(): raise ValueError("The Tailscale app isn't installed.")
        if c.id == "open_app" and await asyncio.to_thread(self.app_running):
            return {"id": c.id, "command": "", "exit_code": 0, "output": "Tailscale is already running.", "ok": True}
        if "{peer}" in c.argv:
            peers = (await self.status()).get("peers", [])
            known = {p["name"] for p in peers} | {p["dns_name"] for p in peers}
            if not peer or peer not in known: raise ValueError("Pick a device from your tailnet.")
        argv = self._argv(c, cli or "", peer)
        line = " ".join(argv)
        if self.policy is not None:
            req = ActionRequest(actor="user", tool_id=f"tailscale:{c.id}", target="tailscale", args={"argv": argv})
            d = self.policy.authorize(req, approval_id=approval_id)
            if d.verdict is Verdict.NEEDS_APPROVAL: return {"id": c.id, "command": line, "needs_approval": True, "approval_id": d.approval_id}
            if not d.allowed: raise PermissionError(d.reason)
        code, out = await asyncio.to_thread(self._run, argv, c.timeout)
        if self._audit: self._audit(decision="tailscale_command", detail={"command": c.id, "exit_code": code})
        return {"id": c.id, "command": line, "exit_code": code, "output": out[:OUT_LIMIT], "ok": code == 0}


class RunIn(BaseModel):
    peer: str = Field(default="", max_length=200)
    approval_id: str | None = Field(default=None, max_length=40)


class ConfigIn(BaseModel):
    autostart: bool


def router(ts: Tailscale) -> APIRouter:
    r = APIRouter()

    @r.get("/v1/tailscale")
    async def status(): return await ts.status()

    @r.put("/v1/tailscale")
    async def configure(c: ConfigIn): return await asyncio.to_thread(ts.configure, c.autostart)

    @r.get("/v1/tailscale/commands")
    async def commands(): return {"commands": await asyncio.to_thread(ts.catalog)}

    @r.post("/v1/tailscale/commands/{cid}")
    async def run(cid: str, b: RunIn):
        try: return await ts.run(cid, peer=b.peer, approval_id=b.approval_id)
        except KeyError: raise HTTPException(404, "No such command.")
        except ValueError as e: raise HTTPException(409, str(e))
        except PermissionError as e: raise HTTPException(403, str(e))

    @r.post("/v1/tailscale/start")
    async def start():
        try: return await ts.run("open_app")
        except ValueError as e: raise HTTPException(409, str(e))

    return r
