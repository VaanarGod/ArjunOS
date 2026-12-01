# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""The Files reader: a user folder, walked with free (no model) skip rules, then bounded content extraction.

Ported from Sentient OS `Sources/FilesSource.swift`. Three free layers decide what never reaches the model, all from filesystem metadata:
  1. subtree pruning (`prune_reason`): .noindex names, dependency/build/dataset directory names, the .metadata_never_index marker, any .git, known project
     manifests, .xcodeproj/.sln bundles, code-density (>=10 extensioned entries and code or data/markup is the majority), and dataset folders (>=100 files,
     >=90% one extension, >=80% machine-generated names). Obsidian and Logseq vaults are always kept. A root the user adds is never itself prune-checked.
  2. per-file rejects (`file_reject_reason`), by name and size only: lock/temp files, boilerplate names (README, LICENSE, ...), empty files, files over ~100 MB.
  3. caps (`capped_newest_first`): a 1-year age cutoff on Downloads only, at most 300 files per directory, the newest 1,000 per root.
Walk bounds: max depth 3, symlinks never followed, hidden entries and package bundles skipped. Items are keyed on DATE ADDED (what Finder shows, future-clamped),
never modification time, so an edit does not reprocess a file. Thresholds were tuned by Sentient on real Macs and are judgment calls.

Changed for ArjunOS: images are not read (the local models here are usually text-only; no vision path yet), the allow-list adds rtf/pptx/xlsx/odt/epub because
ArjunOS already extracts them, text extraction uses `files.extract` (PDF: first 3 pages), and date added falls back to birth time / mtime because Python has no
`addedToDirectoryDate` (a moved file therefore keeps its old date). The knowledge-base folder itself is always excluded so output is never re-ingested.
"""
from __future__ import annotations
import io, os, re, time
from pathlib import Path
from ..files.extract import ExtractionError, UnsupportedFile, extract
from ..security.paths import PathEscape, resolve_within
from .models import Artifact, Bucket, Candidate, Connector

ALLOWED_EXT = {"pdf", "doc", "docx", "md", "txt", "rtf", "pptx", "xlsx", "odt", "epub"}
PER_ROOT_CAP = 1_000
PER_DIR_CAP = 300
MAX_WALK_DEPTH = 3
MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_CONTENT_CHARS = 8_000
PDF_PAGE_LIMIT = 3
DOWNLOADS_MAX_AGE = 365 * 24 * 3600

SKIP_DIR_NAMES = {"node_modules", "bower_components", "jspm_packages", "vendor", "pods", "carthage", "dist", "build", "target", ".build", "__pycache__", "venv",
                  ".venv", ".tox", ".mypy_cache", ".pytest_cache", ".gradle", "deriveddata", ".dart_tool", ".next", ".nuxt", ".svelte-kit", ".angular",
                  "site-packages", "dataset", "datasets", "corpus", "checkpoints"}
PROJECT_MANIFESTS = {"package.json", "Cargo.toml", "go.mod", "Package.swift", "pom.xml", "build.gradle", "build.gradle.kts", "composer.json", "Gemfile",
                     "pyproject.toml", "Pipfile", "requirements.txt", "Makefile", "makefile", "CMakeLists.txt", "mix.exs", "deno.json", "build.sbt"}
CODE_EXT = {"py", "js", "jsx", "ts", "tsx", "mjs", "c", "h", "cpp", "cc", "hpp", "m", "mm", "swift", "java", "kt", "rs", "go", "rb", "php", "cs", "scala", "sh", "lua",
            "dart", "vue", "svelte", "sql", "pl", "r",
            "json", "html", "htm", "css", "scss", "less", "ipynb", "xml", "yaml", "yml", "toml"}          # data/markup: bulk presence = a project or a data dump
PACKAGE_EXT = {"app", "bundle", "framework", "plugin", "kext", "xcodeproj", "xcworkspace", "photoslibrary", "rtfd", "pkg", "playground"}
BOILERPLATE = {"readme", "license", "licence", "copying", "notice", "changelog", "authors", "contributing", "code_of_conduct", "eula"}
_DATASET_NAME = [re.compile(p) for p in (r"^\d+$", r"^[a-z]+[-_ ]?\d{3,}$", r"^[0-9a-f]{12,}$", r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]


def _ext(name: str) -> str:
    return os.path.splitext(name)[1].lstrip(".").lower()


def _is_dataset_name(name: str) -> bool:
    base = os.path.splitext(name)[0].lower()
    if base.startswith(("screenshot", "screen shot", "cleanshot", "img_", "dsc")): return False   # personal gold; the per-directory cap bounds their volume
    return any(p.match(base) for p in _DATASET_NAME)


def prune_reason(directory: str | Path) -> str | None:
    """Why this directory's whole subtree is skipped; None means walk in. The directory listing is read once."""
    d = Path(directory)
    name = d.name
    if name.endswith(".noindex"): return "noindex"
    if name.lower() in SKIP_DIR_NAMES: return "dep/build/dataset dir name"
    try: listing = os.listdir(d)
    except OSError: return None
    names = set(listing)
    if ".metadata_never_index" in names: return "never-index marker"
    if ".obsidian" in names or "logseq" in names: return None                  # Obsidian/Logseq vaults: always keep
    if ".git" in names: return ".git"
    for m in sorted(PROJECT_MANIFESTS):
        if m in names: return f"manifest: {m}"
    for n in listing:
        if n.endswith((".xcodeproj", ".sln")): return f"project bundle: {n}"
    exts = [e for e in (_ext(n) for n in listing) if e]
    code = sum(1 for e in exts if e in CODE_EXT)
    if len(exts) >= 10 and code * 2 >= len(exts): return f"code-density {code}/{len(exts)}"
    if len(exts) >= 100:
        counts: dict = {}
        for e in exts: counts[e] = counts.get(e, 0) + 1
        top_ext, top = max(counts.items(), key=lambda kv: kv[1])
        if top >= 100 and top * 10 >= len(exts) * 9:
            members = [n for n in listing if _ext(n) == top_ext]
            if sum(1 for n in members if _is_dataset_name(n)) * 5 >= len(members) * 4: return f"dataset: {top}x.{top_ext}"
    return None


def file_reject_reason(name: str, size: int | None) -> str | None:
    """Obvious noise refused from NAME and SIZE alone, never by reading the file. Every reject is one model call saved."""
    if name.startswith(("~$", ".~")): return "lock/temp file"
    if size is not None and size == 0: return "empty file"
    if size is not None and size > MAX_FILE_BYTES: return "oversize"
    if os.path.splitext(name)[0].lower() in BOILERPLATE: return "boilerplate doc"
    return None


def added_date(st: os.stat_result, now: float) -> float:
    """Date added, future-clamped so a bad clock cannot poison the pointer. Birth time where the OS has it, else mtime."""
    return min(getattr(st, "st_birthtime", None) or st.st_mtime, now)


def home_relative(p: str) -> str:
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


class FilesSource(Connector):
    kind = "file"

    def __init__(self, root: str | Path, label: str, *, root_id: str | None = None, per_dir_cap: int = PER_DIR_CAP, max_age: float | None = None,
                 exclude: list | None = None, now=time.time):
        self.root, self.label = Path(root), label
        self.cursor_key = "file:" + (root_id or f"custom:{self.root}")
        self.per_dir_cap, self.max_age, self._now = per_dir_cap, max_age, now
        self.exclude = [Path(e).resolve() for e in (exclude or [])]
        self.max_tokens = 4096

    def check(self) -> tuple[bool, str]:
        if not self.root.is_dir(): return False, f"{self.root} was not found."
        if not os.access(self.root, os.R_OK | os.X_OK): return False, f"ArjunOS can't read {self.root}. Check its permissions or grant access."
        return True, "readable"

    def eligible_files(self) -> list:
        """The current eligible set for this root, newest first. No pointers here: the runner decides new vs done."""
        now = self._now()
        root = self.root.resolve()
        rows = []
        for dp, dns, fns in os.walk(root, followlinks=False):
            dpath = Path(dp)
            depth = len(dpath.relative_to(root).parts)
            keep = []
            for d in sorted(dns):
                full = dpath / d
                if d.startswith(".") or _ext(d) in PACKAGE_EXT or full.is_symlink(): continue      # hidden, package bundles, symlinks (loops)
                if any(full.resolve() == e or e in full.resolve().parents for e in self.exclude): continue
                if prune_reason(full) is not None or depth + 1 > MAX_WALK_DEPTH: continue
                keep.append(d)
            dns[:] = keep
            for fn in sorted(fns):
                if fn.startswith("."): continue
                ext = _ext(fn)
                if ext not in ALLOWED_EXT: continue
                p = dpath / fn
                if p.is_symlink(): continue
                try:
                    full = resolve_within(root, p)                                    # sensitive directories (.ssh, .aws, ...) refused
                    st = full.stat()
                except (PathEscape, OSError): continue
                if file_reject_reason(fn, st.st_size): continue
                rows.append((added_date(st, now), str(p), fn, st))
        return self._capped(rows, now)

    def _capped(self, rows: list, now: float) -> list:
        """Newest-first selection under the caps: optional age cutoff, per-directory cap, per-root cap."""
        cutoff = (now - self.max_age) if self.max_age else None
        per_dir: dict = {}
        out = []
        for added, path, name, st in sorted(rows, key=lambda r: (r[0], r[1]), reverse=True):
            if len(out) >= PER_ROOT_CAP: break
            if cutoff is not None and added < cutoff: break                           # sorted: every later row is older
            d = os.path.dirname(path)
            if per_dir.get(d, 0) >= self.per_dir_cap: continue
            per_dir[d] = per_dir.get(d, 0) + 1
            meta = {"path": path, "displayPath": home_relative(path), "name": name, "folder": self.label,
                    "created": time.strftime("%b %d, %Y", time.localtime(added))}
            out.append(((added, path), Candidate(f"file:{path}", "file", added, meta)))
        return out

    def buckets(self, since: dict | None = None) -> list:
        items = self.eligible_files()
        return [Bucket(self.cursor_key, items)] if items else []

    def load(self, cand: Candidate) -> Artifact:
        path = cand.metadata["path"]
        text = extract_text(path)
        if not text and _ext(path) == "pdf":                                   # a scan: hand the first pages' pictures to the runner (it may OCR them)
            try:
                from ..files.scanned import scanned_pages
                return Artifact(cand, "", scanned_pages(Path(path).read_bytes(), max_pages=PDF_PAGE_LIMIT).images)
            except Exception:
                pass
        return Artifact(cand, text)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted and not reader.decrypt(""): return ""
    out = ""
    for page in reader.pages[:PDF_PAGE_LIMIT]:
        out += (page.extract_text() or "") + "\n"
        if len(out) >= MAX_CONTENT_CHARS: break
    return out


def extract_text(path: str) -> str:
    """Bounded content extraction: first 3 PDF pages, everything else through ArjunOS's extractor, then capped at 8,000 characters."""
    data = Path(path).read_bytes()
    if _ext(path) == "pdf":
        try: raw = _pdf_text(data)
        except ImportError as e: raise ExtractionError("PDF support isn't available (pypdf is not installed).") from e
        except Exception as e: raise ExtractionError(f"This PDF could not be read ({type(e).__name__}).") from e
    else:
        try: ex = extract(os.path.basename(path), data)
        except (UnsupportedFile, ExtractionError): raise
        raw = "" if ex.kind == "binary" else ex.text
    return raw.strip()[:MAX_CONTENT_CHARS]


def standard_roots(home: str | Path | None = None) -> dict:
    h = Path(home) if home else Path.home()
    return {"downloads": h / "Downloads", "desktop": h / "Desktop", "documents": h / "Documents"}


def build_sources(selection: list, *, exclude: list | None = None, home: str | Path | None = None, now=time.time) -> list:
    """Selection entries are 'downloads' | 'desktop' | 'documents' or an absolute folder path. Downloads gets the 1-year age cutoff."""
    std = standard_roots(home)
    out, seen = [], set()
    for entry in selection:
        entry = str(entry).strip()
        if entry in std: root, label, rid, age = std[entry], entry.capitalize(), entry, (DOWNLOADS_MAX_AGE if entry == "downloads" else None)
        else:
            root = Path(entry).expanduser(); label, rid, age = root.name or str(root), f"custom:{root}", None
        if str(root) in seen: continue                                                # duplicate paths never inflate the source count
        seen.add(str(root))
        out.append(FilesSource(root, label, root_id=rid, max_age=age, exclude=exclude, now=now))
    # ArjunOS: a chosen folder that holds another chosen one (e.g. the home folder and Downloads) skips it, so no file is read twice
    roots = [s.root for s in out]
    for s in out:
        s.exclude += [Path(r).resolve() for r in roots if r != s.root and Path(s.root).resolve() in Path(r).resolve().parents]
    return out
