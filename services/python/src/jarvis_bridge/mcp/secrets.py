"""MCP credentials in the macOS Keychain instead of the server's JSON file.

A server file keeps every env/header NAME, but a credential's VALUE is replaced with a reference, `keychain:<server>/<env|header>/<NAME>`,
and the value itself goes to the login Keychain (service "ArjunOS MCP Secret", through the same `security` mechanism the cloud keys use).
  * which values move: names that look like credentials (key, token, secret, password, credential, auth, cookie, session, bearer,
    private) and any value the secret redactor recognises; harmless settings such as DEBUG=1 stay readable in the file;
  * the reference is resolved only when the server is started, so the app, the editor, the API and the logs only ever see references;
  * the approval stays bound to what runs: changing a stored secret revokes the approval exactly like editing the file did before;
  * secrets a file no longer mentions are removed from the Keychain; deleting a server deletes its secrets.
"""
from __future__ import annotations
import os, re
from ..security.redact import redact_text

MARK = "keychain:"
SERVICE = "ArjunOS MCP Secret"
_NAME = re.compile(r"(key|token|secret|passw|credential|auth|cookie|session|bearer|private)", re.I)
KINDS = (("env", "env"), ("headers", "header"))


def is_ref(v) -> bool:
    return isinstance(v, str) and v.startswith(MARK)


def is_secret(name: str, value) -> bool:
    if not isinstance(value, str) or not value.strip() or is_ref(value): return False
    return bool(_NAME.search(name)) or redact_text(value) != value


def account(server: str, kind: str, name: str) -> str:
    return f"{server}/{kind}/{name}"


def default_store(state_dir):
    """The login Keychain on macOS; a 0600 file elsewhere. JARVIS_MCP_SECRETS=file|memory overrides (tests use it)."""
    from pathlib import Path
    mode = os.environ.get("JARVIS_MCP_SECRETS", "")
    try:
        from ..workspace.cloud.secrets import KeychainSecrets, FileSecrets, MemorySecrets
    except Exception:                                                     # the shared store is missing: keep working with a private file
        KeychainSecrets = MemorySecrets = None
        FileSecrets = _FileFallback
    if mode == "memory" and MemorySecrets: return MemorySecrets()
    if mode != "file" and KeychainSecrets and os.uname().sysname == "Darwin" and Path("/usr/bin/security").exists():
        return KeychainSecrets(service=SERVICE)
    return FileSecrets(Path(state_dir) / "mcp_secrets.json")


class _FileFallback:
    def __init__(self, path):
        import json, threading
        self.path, self._json, self._lock = path, json, threading.Lock()
    def _load(self):
        try: return self._json.loads(self.path.read_text())
        except Exception: return {}
    def get(self, name): return self._load().get(name)
    def set(self, name, value):
        with self._lock:
            d = self._load(); d[name] = value
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f: self._json.dump(d, f)
    def delete(self, name):
        with self._lock:
            d = self._load(); d.pop(name, None)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f: self._json.dump(d, f)


class SecretVault:
    def __init__(self, store):
        self.store = store

    def refs(self, cfg: dict | None) -> set:
        out = set()
        for key, _ in KINDS:
            for v in ((cfg or {}).get(key) or {}).values():
                if is_ref(v): out.add(v[len(MARK):])
        return out

    def plaintext_count(self, cfg: dict) -> int:
        return sum(1 for key, _ in KINDS for n, v in (cfg.get(key) or {}).items() if is_secret(n, v))

    def externalize(self, server: str, cfg: dict) -> tuple[dict, int]:
        """A copy of cfg with every credential replaced by a reference (the values are written to the store first). Returns (copy, moved)."""
        out, moved = dict(cfg), 0
        for key, kind in KINDS:
            vals = cfg.get(key)
            if not isinstance(vals, dict): continue
            new = {}
            for n, v in vals.items():
                if is_secret(n, v):
                    acct = account(server, kind, n)
                    self.store.set(acct, v)                                   # raises if the Keychain refuses: the file is then not rewritten
                    new[n] = MARK + acct; moved += 1
                else:
                    new[n] = v
            out[key] = new
        return out, moved

    def resolve(self, cfg: dict, *, strict: bool = False) -> dict:
        """cfg with references replaced by the stored values. A missing value stays a reference (strict=True raises KeyError)."""
        out = dict(cfg)
        for key, _ in KINDS:
            vals = cfg.get(key)
            if not isinstance(vals, dict): continue
            new = {}
            for n, v in vals.items():
                if is_ref(v):
                    got = self.store.get(v[len(MARK):])
                    if got is None and strict: raise KeyError(n)
                    new[n] = got if got is not None else v
                else:
                    new[n] = v
            out[key] = new
        return out

    def forget(self, accounts) -> None:
        for a in accounts:
            try: self.store.delete(a)
            except Exception: pass
