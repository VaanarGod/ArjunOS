# SPDX-License-Identifier: AGPL-3.0-only
# Plays the role of Odysseus companion's POST /api/companion/pair (admin-only minting) and its LAN binding, driven
# from the Mac app instead of an admin web page.
"""Turns the remote-access listener on and off and pairs devices. Off by default."""
from __future__ import annotations
import json, os
from pathlib import Path
from .pairing import TokenStore, lan_ip_candidates, pairing_payload, pairing_url, is_tailscale
from .server import create_companion_app, _QuietServer
from .chatsync import ChatSync, clean_appearance

DEFAULT_PORT = 8766


class Companion:
    def __init__(self, ws, state_dir: Path, *, server_factory=_QuietServer, addresses=lan_ip_candidates, conversations_dir: Path | None = None):
        self.ws = ws
        # the Mac app's chats live next to the bridge's state folder (Application Support/JarvisOS/conversations)
        self.chats = ChatSync(conversations_dir or Path(state_dir).parent / "conversations", Path(state_dir) / "companion_trash")
        self.path = Path(state_dir) / "companion.json"
        self.tokens = TokenStore(Path(state_dir) / "companion_tokens.json")
        self._factory, self._addresses = server_factory, addresses
        try: self.cfg = json.loads(self.path.read_text())
        except (OSError, ValueError): self.cfg = {}
        self.server = None; self.error: str | None = None

    @property
    def enabled(self) -> bool: return bool(self.cfg.get("enabled"))
    @property
    def port(self) -> int: return int(self.cfg.get("port") or DEFAULT_PORT)
    @property
    def share_activity(self) -> bool: return bool(self.cfg.get("share_activity"))      # agents + activity on paired phones; off by default

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f: json.dump(self.cfg, f)
        os.replace(tmp, self.path)

    def status(self) -> dict:
        addrs = self._addresses()
        return {"enabled": self.enabled, "running": self.server is not None, "port": self.port, "error": self.error,
                "share_activity": self.share_activity,
                "addresses": [{"host": a, "tailscale": is_tailscale(a), "url": f"http://{a}:{self.port}/"} for a in addrs],
                "devices": self.tokens.list()}

    async def startup(self):
        if self.enabled: await self._start()

    async def _start(self):
        await self._stop()
        app = create_companion_app(self.ws, self.tokens)
        srv = self._factory(app, "0.0.0.0", self.port)
        try: await srv.start(); self.server = srv; self.error = None
        except OSError as e: self.error = f"Couldn't listen on port {self.port}: {e}"; self.server = None

    async def _stop(self):
        if self.server: await self.server.stop()
        self.server = None

    async def configure(self, enabled: bool, port: int | None = None, share_activity: bool | None = None) -> dict:
        if share_activity is not None and enabled == self.enabled and (port or self.port) == self.port:
            self.cfg["share_activity"] = bool(share_activity); self._save()               # no restart needed
            self.ws.audit(decision="remote_share_activity_" + ("on" if share_activity else "off"))
            return self.status()
        self.cfg = {**self.cfg, "enabled": enabled, "port": port or self.port}
        if share_activity is not None: self.cfg["share_activity"] = bool(share_activity)
        self._save()
        if enabled: await self._start()
        else: await self._stop(); self.error = None
        self.ws.audit(decision="remote_access_" + ("on" if enabled else "off"), detail={"port": self.port})
        return self.status()

    def pair(self, name: str, host: str | None = None) -> dict:
        addrs = self._addresses()
        h = host if host in addrs else (addrs[0] if addrs else None)
        if not h: raise ValueError("This Mac has no Wi-Fi or Tailscale address right now.")
        row, raw = self.tokens.mint(name)
        self.ws.audit(decision="remote_device_paired", target=row["id"])
        return {"device": row, "token": raw, "host": h, "port": self.port, "url": pairing_url(h, self.port, raw),
                "payload": pairing_payload(h, self.port, raw)}

    def revoke(self, tid: str) -> bool:
        ok = self.tokens.revoke(tid)
        if ok: self.ws.audit(decision="remote_device_removed", target=tid)
        return ok

    # ---- appearance shared by the Mac app and paired phones (design + black tint); newest change wins ----
    @property
    def appearance(self) -> dict | None: return self.cfg.get("appearance")

    def set_appearance(self, d: dict) -> dict | None:
        a = clean_appearance(d)
        if a is None: return None
        cur = self.appearance
        if cur and float(cur.get("updated") or 0) > a["updated"]: return cur          # an older change arriving late never wins
        self.cfg["appearance"] = a; self._save()
        return a

    async def close(self): await self._stop()
