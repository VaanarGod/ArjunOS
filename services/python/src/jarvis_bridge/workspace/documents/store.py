# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/document/document_routes.py (create, library, save with version history, restore, archive,
# delete) for one user, one JSON file per document instead of SQLAlchemy.
"""Documents and their versions."""
from __future__ import annotations
import json, os, re, threading, uuid
from datetime import datetime
from pathlib import Path

MAX_CONTENT = 1_000_000
MAX_VERSIONS = 50
LANGUAGES = ("markdown", "text", "email", "python", "swift", "javascript", "typescript", "html", "css", "json", "yaml", "shell", "sql", "csv")
_ID = re.compile(r"^[a-f0-9]{32}$")


class DocError(ValueError):
    def __init__(self, status: int, message: str, doc: dict | None = None):
        super().__init__(message); self.status, self.doc = status, doc


def _now() -> str: return datetime.now().isoformat(timespec="seconds")


def summary(d: dict) -> dict:
    words = len((d.get("content") or "").split())
    return {k: d.get(k) for k in ("id", "title", "language", "version", "archived", "created_at", "updated_at")} | {"words": words}


def view(d: dict) -> dict:
    return {k: v for k, v in d.items() if k != "versions"} | {"version_count": len(d.get("versions") or [])}


class DocStore:
    def __init__(self, root: Path):
        self.dir = Path(root); self.dir.mkdir(parents=True, exist_ok=True); self._lock = threading.RLock()

    def _path(self, did: str) -> Path:
        if not _ID.match(did or ""): raise DocError(404, "No such document.")
        return self.dir / f"{did}.json"

    def _write(self, d: dict):
        p = self._path(d["id"]); tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8"); os.replace(tmp, p)

    def get(self, did: str) -> dict:
        p = self._path(did)
        if not p.exists(): raise DocError(404, "No such document.")
        return json.loads(p.read_text(encoding="utf-8"))

    def library(self, *, archived: bool = False, q: str = "") -> list[dict]:
        out = []
        for p in self.dir.glob("*.json"):
            try: d = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError): continue
            if bool(d.get("archived")) != archived: continue
            if q and q.lower() not in (d.get("title") or "").lower() and q.lower() not in (d.get("content") or "").lower(): continue
            out.append(summary(d))
        return sorted(out, key=lambda r: r["updated_at"] or "", reverse=True)

    def _check(self, title: str, content: str, language: str):
        if len(content) > MAX_CONTENT or len(title) > 300: raise DocError(413, "That document is too large.")
        if language not in LANGUAGES: raise DocError(422, f"language must be one of {LANGUAGES}")

    def create(self, title: str, content: str = "", language: str = "markdown") -> dict:
        self._check(title, content, language)
        with self._lock:
            d = {"id": uuid.uuid4().hex, "title": title.strip() or "Untitled", "language": language, "content": content, "version": 1,
                 "archived": False, "created_at": _now(), "updated_at": _now(),
                 "versions": [{"n": 1, "at": _now(), "source": "user", "summary": "Created", "content": content}]}
            self._write(d); return view(d)

    def save(self, did: str, *, content: str | None = None, title: str | None = None, language: str | None = None,
             base_version: int | None = None, source: str = "user", note: str = "") -> dict:
        """A content save must name the version the editor was showing; a different one gets a 409 with the current document."""
        with self._lock:
            d = self.get(did)
            if content is not None and content != d["content"]:
                if base_version != d["version"]: raise DocError(409, "This document changed since you opened it.", view(d))
                self._check(title or d["title"], content, language or d["language"])
                d["version"] += 1; d["content"] = content
                d["versions"].append({"n": d["version"], "at": _now(), "source": source, "summary": note or ("Edited" if source == "user" else "AI edit"), "content": content})
                del d["versions"][:-MAX_VERSIONS]
            if title is not None: d["title"] = title.strip()[:300] or d["title"]
            if language is not None:
                if language not in LANGUAGES: raise DocError(422, f"language must be one of {LANGUAGES}")
                d["language"] = language
            d["updated_at"] = _now(); self._write(d); return view(d)

    def set_archived(self, did: str, on: bool) -> dict:
        with self._lock:
            d = self.get(did); d["archived"] = bool(on); d["updated_at"] = _now(); self._write(d); return view(d)

    def delete(self, did: str):
        with self._lock:
            p = self._path(did)
            if not p.exists(): raise DocError(404, "No such document.")
            p.unlink()

    def versions(self, did: str) -> list[dict]:
        return [{k: v[k] for k in ("n", "at", "source", "summary")} | {"chars": len(v["content"])} for v in reversed(self.get(did)["versions"])]

    def version(self, did: str, n: int) -> dict:
        v = next((v for v in self.get(did)["versions"] if v["n"] == n), None)
        if v is None: raise DocError(404, "No such version.")
        return v

    def restore(self, did: str, n: int) -> dict:
        with self._lock:
            d = self.get(did); v = self.version(did, n)
            return self.save(did, content=v["content"], base_version=d["version"], source="restore", note=f"Restored version {n}")
