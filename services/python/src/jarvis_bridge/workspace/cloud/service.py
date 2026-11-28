# SPDX-License-Identifier: AGPL-3.0-only
# Follows the provider/endpoint model of Odysseus routes/model_routes.py and src/endpoint_resolver.py:
# a user-added hosted endpoint = preset base URL + the user's API key, listed alongside local models.
"""Hosted providers the user switched on. Off by default; blocked entirely in offline mode."""
from __future__ import annotations
import json, re, threading, time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from ...inference.base import ProviderError, ErrorKind
from ...inference.openai_compat import OpenAICompatProvider
from ...security.netguard import NetPolicy, validate_endpoint, EndpointRejected
from .anthropic import AnthropicProvider
from .presets import PRESETS, Preset, endpoint_key, is_cloud_key, KEY_PREFIX
from .secrets import SecretStore

_CUSTOM_ID = re.compile(r"^custom-[a-z0-9][a-z0-9-]{0,30}$")


class CloudError(ValueError):
    pass


@dataclass
class Connected:
    id: str
    label: str
    base_url: str
    kind: str
    enabled: bool = True


class CloudService:
    def __init__(self, state_dir: Path, secrets: SecretStore, *, offline: bool = False, transport=None, audit=None):
        self.path = Path(state_dir) / "cloud.json"
        self.secrets, self.offline, self.transport = secrets, offline, transport
        self.audit = audit or (lambda **kw: None)
        self._lock = threading.Lock()
        self._providers: dict = {}
        self._models: dict = {}                       # key -> (time, [ModelInfo])
        self._state = self._load()

    # ---- persistence (no keys here: they live in the SecretStore) ----
    def _load(self) -> dict:
        try: d = json.loads(self.path.read_text())
        except (OSError, ValueError): d = {}
        if not isinstance(d, dict): d = {}
        d.setdefault("providers", {}); d.setdefault("share_personal_context", False)
        return d

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp"); tmp.write_text(json.dumps(self._state, indent=1)); tmp.replace(self.path)

    @property
    def share_personal_context(self) -> bool: return bool(self._state.get("share_personal_context"))

    def set_share_personal_context(self, on: bool):
        with self._lock: self._state["share_personal_context"] = bool(on); self._save()

    # ---- catalogue ----
    def _entry(self, pid: str) -> Connected | None:
        e = self._state["providers"].get(pid)
        if not isinstance(e, dict): return None
        p = PRESETS.get(pid)
        if p: return Connected(pid, p.label, p.base_url, p.kind, bool(e.get("enabled", True)))
        if _CUSTOM_ID.match(pid) and isinstance(e.get("base_url"), str):
            return Connected(pid, str(e.get("label") or pid), e["base_url"], "openai", bool(e.get("enabled", True)))
        return None

    def connected(self) -> list[Connected]:
        return [c for pid in self._state["providers"] if (c := self._entry(pid))]

    def status(self) -> dict:
        conn = {c.id: c for c in self.connected()}
        presets = [{"id": p.id, "label": p.label, "base_url": p.base_url, "kind": p.kind, "key_url": p.key_url, "key_prefix": p.key_prefix,
                    "connected": p.id in conn, "enabled": conn[p.id].enabled if p.id in conn else False} for p in PRESETS.values()]
        custom = [{"id": c.id, "label": c.label, "base_url": c.base_url, "kind": c.kind, "key_url": "", "key_prefix": "",
                   "connected": True, "enabled": c.enabled} for c in conn.values() if c.id not in PRESETS]
        return {"offline_mode": self.offline, "share_personal_context": self.share_personal_context, "providers": presets + custom}

    # ---- connect / disconnect ----
    def _policy(self, base_url: str) -> NetPolicy:
        host = urlsplit(base_url).hostname or ""
        return NetPolicy(allow_remote=True, offline_mode=self.offline, allowlist=frozenset({host}))

    def connect(self, pid: str, api_key: str, *, base_url: str | None = None, label: str | None = None) -> Connected:
        if self.offline: raise CloudError("Offline mode is on, so hosted models are switched off.")
        api_key = (api_key or "").strip()
        if not (8 <= len(api_key) <= 400) or any(c.isspace() for c in api_key): raise CloudError("That doesn't look like an API key.")
        entry: dict = {"enabled": True}
        if pid not in PRESETS:
            if not _CUSTOM_ID.match(pid or ""): raise CloudError("Unknown provider.")
            if not base_url: raise CloudError("A custom provider needs its https base URL (ending in /v1).")
            try: base_url = validate_endpoint(base_url, NetPolicy(allow_remote=True, offline_mode=self.offline))
            except EndpointRejected as e: raise CloudError(str(e))
            entry |= {"base_url": base_url, "label": (label or pid)[:60]}
        self.secrets.set(pid, api_key)
        with self._lock: self._state["providers"][pid] = entry; self._save()
        self._drop(pid)
        self.audit(actor="user", decision="cloud_provider_connected", target=pid)
        return self._entry(pid)

    def set_enabled(self, pid: str, on: bool):
        with self._lock:
            e = self._state["providers"].get(pid)
            if not isinstance(e, dict): raise CloudError("That provider isn't connected.")
            e["enabled"] = bool(on); self._save()
        self._drop(pid)

    def disconnect(self, pid: str) -> bool:
        with self._lock:
            had = self._state["providers"].pop(pid, None) is not None; self._save()
        self.secrets.delete(pid); self._drop(pid)
        if had: self.audit(actor="user", decision="cloud_provider_removed", target=pid)
        return had

    def _drop(self, pid: str):
        key = endpoint_key(pid); self._models.pop(key, None)
        p = self._providers.pop(key, None)
        if p is not None:
            import asyncio
            try: asyncio.get_running_loop().create_task(p.aclose())
            except RuntimeError: pass

    # ---- providers for the chat layer ----
    def usable_keys(self) -> list[str]:
        if self.offline: return []
        return [endpoint_key(c.id) for c in self.connected() if c.enabled]

    def provider(self, key: str):
        if not is_cloud_key(key): raise CloudError("not a cloud endpoint")
        if self.offline: raise ProviderError(ErrorKind.REJECTED, "offline mode is on: hosted models are disabled")
        pid = key[len(KEY_PREFIX):]; c = self._entry(pid)
        if c is None or not c.enabled: raise ProviderError(ErrorKind.NOT_FOUND, f"cloud provider {pid!r} is not connected or is switched off")
        p = self._providers.get(key)
        if p is None:
            api_key = self.secrets.get(pid)
            if not api_key: raise ProviderError(ErrorKind.AUTH, f"no API key saved for {c.label}; add it again in Settings → Cloud models")
            if c.kind == "anthropic":
                p = AnthropicProvider(c.base_url, provider_id=key, api_key=api_key, policy=self._policy(c.base_url), transport=self.transport)
            else:
                p = OpenAICompatProvider(c.base_url, provider_id=key, display_name=c.label, api_key=api_key, policy=self._policy(c.base_url),
                                         local=False, timeout=300.0, transport=self.transport)
            self._providers[key] = p
        return p

    async def list_models(self, key: str, *, max_age: float = 600.0) -> list:
        hit = self._models.get(key)
        if hit and time.monotonic() - hit[0] < max_age: return hit[1]
        models = await self.provider(key).list_models()
        self._models[key] = (time.monotonic(), models)
        return models

    async def test(self, pid: str) -> dict:
        try:
            ms = await self.list_models(endpoint_key(pid), max_age=0)
            return {"ok": True, "models": len(ms)}
        except ProviderError as e:
            return {"ok": False, "error": e.as_dict()}

    async def close(self):
        for p in list(self._providers.values()):
            try: await p.aclose()
            except Exception: pass
        self._providers.clear()
