# SPDX-License-Identifier: AGPL-3.0-only
# Plays the role of Odysseus src/api_key_manager.py (per-provider key storage), but keeps keys in
# the macOS Keychain instead of a Fernet-encrypted JSON file.
"""API keys for hosted providers. On macOS they live in the login Keychain; never in settings files or logs."""
from __future__ import annotations
import json, os, subprocess, sys, threading
from pathlib import Path

SERVICE = "ArjunOS Cloud API Key"


class SecretStore:
    def get(self, name: str) -> str | None: raise NotImplementedError
    def set(self, name: str, value: str) -> None: raise NotImplementedError
    def delete(self, name: str) -> None: raise NotImplementedError


class MemorySecrets(SecretStore):
    """For tests."""
    def __init__(self): self._d: dict = {}
    def get(self, name): return self._d.get(name)
    def set(self, name, value): self._d[name] = value
    def delete(self, name): self._d.pop(name, None)


class KeychainSecrets(SecretStore):
    """The macOS login Keychain through /usr/bin/security (no extra dependency, nothing on disk)."""
    def __init__(self, service: str = SERVICE, exe: str = "/usr/bin/security"):
        self.service, self.exe = service, exe

    def _run(self, *args, stdin: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([self.exe, *args], input=stdin, capture_output=True, text=True, timeout=15)

    def get(self, name):
        r = self._run("find-generic-password", "-s", self.service, "-a", name, "-w")
        return r.stdout.rstrip("\n") if r.returncode == 0 and r.stdout.strip() else None

    def set(self, name, value):
        # -U updates an existing item. The value goes on argv only for the duration of this call;
        # `security` has no stdin mode for -w on all macOS versions.
        r = self._run("add-generic-password", "-U", "-s", self.service, "-a", name, "-l", f"ArjunOS {name}", "-w", value)
        if r.returncode != 0: raise OSError("Could not save the key to the Keychain: " + (r.stderr.strip()[:200] or f"exit {r.returncode}"))

    def delete(self, name):
        self._run("delete-generic-password", "-s", self.service, "-a", name)


class FileSecrets(SecretStore):
    """Fallback off macOS: a 0600 JSON file in the bridge's private state folder."""
    def __init__(self, path: Path):
        self.path, self._lock = Path(path), threading.Lock()

    def _load(self) -> dict:
        try: d = json.loads(self.path.read_text())
        except (OSError, ValueError): return {}
        return d if isinstance(d, dict) else {}

    def _save(self, d: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f: json.dump(d, f)
        os.replace(tmp, self.path)

    def get(self, name):
        v = self._load().get(name); return v if isinstance(v, str) else None
    def set(self, name, value):
        with self._lock: d = self._load(); d[name] = value; self._save(d)
    def delete(self, name):
        with self._lock: d = self._load(); d.pop(name, None); self._save(d)


def default_store(state_dir: Path) -> SecretStore:
    if sys.platform == "darwin" and Path("/usr/bin/security").exists():
        return KeychainSecrets()
    return FileSecrets(Path(state_dir) / "cloud_keys.json")
