# SPDX-License-Identifier: Apache-2.0
"""A tiny owner-only JSON file with atomic writes, shared by the studio stores."""
from __future__ import annotations
import json, os, re, tempfile, threading, uuid
from pathlib import Path

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def valid_id(value: str) -> bool:
    return bool(_ID.fullmatch(value or ""))


class JsonFile:
    def __init__(self, path: Path, default):
        self.path = Path(path)
        self._default = default
        self._lock = threading.RLock()

    def read(self):
        with self._lock:
            try: data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError): return json.loads(json.dumps(self._default))
            return data if isinstance(data, type(self._default)) else json.loads(json.dumps(self._default))

    def write(self, data) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".tmp-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f: json.dump(data, f, indent=1, ensure_ascii=False)
                os.chmod(tmp, 0o600); os.replace(tmp, self.path)
            except BaseException:
                try: os.unlink(tmp)
                except OSError: pass
                raise

    def update(self, fn):
        with self._lock:
            data = self.read(); out = fn(data); self.write(data); return out
