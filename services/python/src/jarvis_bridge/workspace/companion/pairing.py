# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus companion/pairing.py: host validation, LAN address discovery, pairing payload, and one-time-shown
# chat-scoped tokens (Odysseus stores a bcrypt hash and an 8-char prefix; tokens here are 256-bit random, so SHA-256 suffices).
"""Pairing codes and the addresses a phone can reach this Mac on."""
from __future__ import annotations
import hashlib, hmac, ipaddress, json, os, re, secrets, socket, threading, time, uuid
from pathlib import Path

PAIRING_VERSION = 1
COMPANION_SCOPE = "chat"
MAX_TOKENS = 20

_COMPANION_IPV4_NETWORKS = tuple(ipaddress.ip_network(c) for c in (
    "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))   # Odysseus list minus link-local
_DNS_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")


def valid_client_host(host: str) -> bool:
    """Odysseus _valid_companion_client_host: a LAN/Tailscale IPv4 address, a single-label name, or a .local name."""
    host = (host or "").lower()
    if not host or len(host) > 253 or not host.isascii() or "%" in host: return False
    try: address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if any(not _DNS_LABEL_RE.fullmatch(l) for l in labels): return False
        if any(l.startswith("xn--") for l in labels): return False
        if len(labels) == 1 and (labels[0].isdigit() or re.fullmatch(r"0x[0-9a-f]*", labels[0]) is not None): return False
        return len(labels) == 1 or (len(labels) >= 2 and labels[-1] == "local")
    return isinstance(address, ipaddress.IPv4Address) and any(address in n for n in _COMPANION_IPV4_NETWORKS)


def is_tailscale(ip: str) -> bool:
    try: return ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10")
    except ValueError: return False


def lan_ip_candidates() -> list[str]:
    """Odysseus lan_ip_candidates: the egress interface first (UDP connect sends nothing), then hostname addresses."""
    out: list[str] = []
    def add(ip):
        if ip and ip not in out and not ip.startswith("127.") and valid_client_host(ip): out.append(ip)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.connect(("10.255.255.255", 1)); add(s.getsockname()[0])      # a private target, so no route to the internet is needed
    except OSError: pass
    finally: s.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET): add(info[4][0])
    except OSError: pass
    try:                                                                   # Tailscale and other interfaces (macOS has no SIOCGIFCONF in socket)
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET: add(a.address)
    except Exception: pass
    return sorted(out, key=lambda ip: (is_tailscale(ip), out.index(ip)))


def pairing_payload(host: str, port: int, token: str) -> dict:
    """The exact JSON a client scans / accepts (Odysseus keys)."""
    return {"v": PAIRING_VERSION, "host": host, "port": port, "token": token}


def pairing_url(host: str, port: int, token: str) -> str:
    """Opening this on the phone loads the web app; the token sits in the #fragment, which browsers never send to servers."""
    return f"http://{host}:{port}/#t={token}"


def _hash(raw: str) -> str: return hashlib.sha256(raw.encode()).hexdigest()


class TokenStore:
    """Paired devices. Only a hash and an 8-char prefix are kept; the raw token is shown once."""
    def __init__(self, path: Path):
        self.path, self._lock = Path(path), threading.Lock()
        try: self.rows = json.loads(self.path.read_text())
        except (OSError, ValueError): self.rows = []
        if not isinstance(self.rows, list): self.rows = []

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f: json.dump(self.rows, f)
        os.replace(tmp, self.path)

    def mint(self, name: str = "Phone") -> tuple[dict, str]:
        raw = "arj_" + secrets.token_urlsafe(32)
        row = {"id": uuid.uuid4().hex[:8], "name": (name or "Phone").strip()[:60] or "Phone", "prefix": raw[:8], "hash": _hash(raw),
               "scopes": COMPANION_SCOPE, "created": time.time(), "last_used": None}
        with self._lock:
            if len(self.rows) >= MAX_TOKENS: raise ValueError(f"You can pair up to {MAX_TOKENS} devices. Remove one first.")
            self.rows.append(row); self._save()
        return self.public(row), raw

    def check(self, raw: str) -> dict | None:
        if not raw or not raw.startswith("arj_") or len(raw) > 100: return None
        h = _hash(raw)
        for r in self.rows:
            if hmac.compare_digest(r["hash"], h):
                if not r.get("last_used") or time.time() - r["last_used"] > 60:
                    with self._lock: r["last_used"] = time.time(); self._save()
                return r
        return None

    def revoke(self, tid: str) -> bool:
        with self._lock:
            n = len(self.rows); self.rows = [r for r in self.rows if r["id"] != tid]
            if len(self.rows) != n: self._save(); return True
        return False

    def revoke_all(self):
        with self._lock: self.rows = []; self._save()

    @staticmethod
    def public(r: dict) -> dict: return {k: r.get(k) for k in ("id", "name", "prefix", "created", "last_used")}

    def list(self) -> list[dict]: return [self.public(r) for r in self.rows]
