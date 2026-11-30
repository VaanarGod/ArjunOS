"""The one place ArjunOS downloads anything: models and tools a feature needs, only after the user agreed in the app.

Rules (each one is tested):
  * nothing starts without consent: the app shows what the item is, its size, its license and where it goes, and sends consent=true
    only after the user clicked; the audit log records every start, finish and delete;
  * offline mode blocks every download;
  * pinned sources only: Ollama models are pulled by the LOCAL Ollama (POST /api/pull on loopback; Ollama fetches from its own registry),
    files only from https://huggingface.co and https://github.com (release assets). Every redirect hop is checked again and must stay on
    those hosts' own download domains; private/link-local addresses are refused (DNS rebinding);
  * files land under <state>/models/<item> (Ollama models stay in Ollama's own store); a partial file is kept as .part and resumed
    with an HTTP Range request; a published SHA-256 (or exact size) is verified before the file is moved into place;
  * archives are unpacked with path checks (no absolute paths, no "..", no links pointing outside), so an archive cannot write elsewhere.
"""
from __future__ import annotations
import asyncio, hashlib, json, os, shutil, stat, tarfile, time, zipfile
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urljoin
import httpx
from ..security.netguard import NetPolicy, validate_endpoint, EndpointRejected, is_loopback_url

START_HOSTS = {"huggingface.co", "github.com"}
HOP_HOSTS = {"huggingface.co", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com", "codeload.github.com"}
HOP_SUFFIXES = (".huggingface.co", ".hf.co", ".xethub.hf.co")
MAX_REDIRECTS = 6
CHUNK = 1 << 16


class DownloadError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message); self.status = status


@dataclass(frozen=True)
class Item:
    id: str
    kind: str                       # ollama | file | archive | files
    title: str
    purpose: str                    # embeddings | vision | speech_input | speech_output | ...
    license: str
    size: int                       # bytes (approximate for Ollama models: the registry decides)
    model: str = ""                 # ollama: the model name to pull
    url: str = ""                   # file/archive: the pinned https URL
    sha256: str = ""                # published checksum, when the source publishes one
    exact_size: bool = False        # `size` is the exact byte count (checked when there is no checksum)
    dest: str = ""                  # file: path under models/;  archive: folder under models/
    executables: tuple = ()         # archive: files (relative to dest) to mark executable
    min_ram_gb: float = 0.0         # suggested only when the Mac has at least this much memory
    homepage: str = ""
    note: str = ""
    files: tuple = ()               # kind "files": ((pinned url, path under dest, sha256 or "", exact size), ...), all verified


@dataclass
class Job:
    item: str
    state: str = "queued"           # queued | running | verifying | done | failed | cancelled
    done_bytes: int = 0
    total_bytes: int | None = None
    status: str = ""                # what the engine says it is doing
    error: str | None = None
    started: float = field(default_factory=time.time)
    finished: float | None = None


def is_pinned_hop(url: str, *, first: bool) -> bool:
    p = urlsplit(url)
    if p.scheme != "https" or p.username or p.password or not p.hostname: return False
    h = p.hostname.lower()
    if first:
        if h not in START_HOSTS: return False
        if h == "github.com" and "/releases/download/" not in p.path: return False       # GitHub: release assets only
        return True
    return h in HOP_HOSTS or h.endswith(HOP_SUFFIXES)


def _safe_members(names: list, root: Path) -> None:
    base = root.resolve()
    for n in names:
        if n.startswith(("/", "\\")) or ".." in Path(n).parts: raise DownloadError(422, f"the archive contains an unsafe path: {n[:120]}")
        if not (base / n).resolve().is_relative_to(base): raise DownloadError(422, f"the archive contains an unsafe path: {n[:120]}")


def extract_archive(path: Path, dest: Path) -> None:
    """Unpack .zip / .tar.gz / .tar.xz / .tgz into `dest` (which must be empty or missing). Links and special files are refused."""
    dest.mkdir(parents=True, exist_ok=True)
    name = path.name.lower()
    if name.endswith(".zip") or zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            infos = z.infolist(); _safe_members([i.filename for i in infos], dest)
            for i in infos:
                mode = (i.external_attr >> 16) & 0o177777
                if stat.S_ISLNK(mode): raise DownloadError(422, "the archive contains a symbolic link")
                z.extract(i, dest)
                if mode & 0o111 and not i.is_dir(): os.chmod(dest / i.filename, 0o755)
        return
    with tarfile.open(path) as t:
        members = t.getmembers(); _safe_members([m.name for m in members], dest)
        for m in members:
            if not (m.isfile() or m.isdir()): raise DownloadError(422, "the archive contains a link or special file")
        t.extractall(dest, filter="data")


class DownloadManager:
    def __init__(self, models_dir: str | Path, catalog: list, *, offline: bool = False, audit: Callable | None = None,
                 ollama_url: Callable[[], str | None] = lambda: None, transport: httpx.AsyncBaseTransport | None = None,
                 resolver=None, clock=time.time):
        self.dir = Path(models_dir); self.dir.mkdir(parents=True, exist_ok=True)
        self.catalog = {i.id: i for i in catalog}
        self.offline, self._audit, self._ollama_url = offline, audit or (lambda **kw: None), ollama_url
        self._transport, self._resolver, self._clock = transport, resolver, clock
        self.jobs: dict = {}
        self._tasks: dict = {}
        self._ollama_cache: tuple = (0.0, set())

    def add(self, items: list) -> None:
        for i in items: self.catalog[i.id] = i

    def item(self, item_id: str) -> Item:
        it = self.catalog.get(item_id)
        if it is None: raise DownloadError(404, "unknown download")
        return it

    def path_of(self, it: Item) -> Path:
        return self.dir / (it.dest or it.id)

    # ------------------------------------------------------------ what is installed
    async def ollama_models(self, *, fresh: bool = False) -> set:
        at, names = self._ollama_cache
        if not fresh and time.monotonic() - at < 5: return names
        url = self._ollama_url()
        if not url: return set()
        try:
            async with httpx.AsyncClient(base_url=url, timeout=5, transport=self._transport, follow_redirects=False) as c:
                r = await c.get("/api/tags"); r.raise_for_status()
                names = set()
                for m in r.json().get("models", []):
                    n = m.get("model") or m.get("name") or ""
                    names.add(n); names.add(n.removesuffix(":latest"))
        except Exception:
            names = set()
        self._ollama_cache = (time.monotonic(), names)
        return names

    async def installed(self, it: Item) -> bool:
        if it.kind == "ollama":
            m = await self.ollama_models()
            return it.model in m or it.model.removesuffix(":latest") in m
        p = self.path_of(it)
        if it.kind == "file": return p.is_file()
        if not (p.is_dir() and (p / ".complete").is_file()): return False                                 # archive and files: marked complete
        if it.kind == "archive" and it.url:                                                                # an archive from an older pin is out of date
            try: was = json.loads((p / ".complete").read_text()).get("url")
            except (OSError, ValueError): was = None
            if was and was != it.url: return False
        return True

    async def view(self) -> dict:
        items = []
        for it in self.catalog.values():
            d = asdict(it); d["executables"] = list(it.executables); d["files"] = [f[1] for f in it.files]
            d["installed"] = await self.installed(it)
            d["stored_at"] = "Ollama's model store (~/.ollama/models)" if it.kind == "ollama" else str(self.path_of(it))
            j = self.jobs.get(it.id)
            d["job"] = asdict(j) if j else None
            items.append(d)
        return {"items": items, "offline": self.offline, "models_dir": str(self.dir), "ollama": bool(self._ollama_url())}

    # ------------------------------------------------------------ start / cancel / delete
    def start(self, item_id: str, *, consent: bool) -> Job:
        it = self.item(item_id)
        if self.offline: raise DownloadError(403, "Offline mode is on: downloads are blocked. Turn offline mode off in Settings → Privacy first.")
        if not consent: raise DownloadError(400, "Downloads need your consent in the app first.")
        if it.kind == "ollama":
            u = self._ollama_url()
            if not u or not is_loopback_url(u): raise DownloadError(409, "Ollama isn't running on this Mac, so this model can't be added. Start Ollama and try again.")
        elif it.kind == "files":
            if not it.files or not all(is_pinned_hop(f[0], first=True) for f in it.files): raise DownloadError(422, "This download is not from a pinned source.")
        elif not is_pinned_hop(it.url, first=True):
            raise DownloadError(422, "This download is not from a pinned source.")
        running = self._tasks.get(item_id)
        if running and not running.done(): return self.jobs[item_id]
        job = Job(item_id); self.jobs[item_id] = job
        self._audit(actor="user", decision="download_started", detail={"item": it.id, "kind": it.kind, "size": it.size, "source": it.model or urlsplit(it.url).hostname})
        self._tasks[item_id] = asyncio.get_running_loop().create_task(self._run(it, job))
        return job

    def cancel(self, item_id: str) -> bool:
        t = self._tasks.get(item_id)
        if t and not t.done():
            t.cancel(); return True
        return False

    async def wait(self, item_id: str) -> Job:
        t = self._tasks.get(item_id)
        if t:
            try: await t
            except BaseException: pass
        return self.jobs[item_id]

    async def delete(self, item_id: str) -> dict:
        it = self.item(item_id)
        if (t := self._tasks.get(item_id)) and not t.done(): raise DownloadError(409, "Cancel the download first.")
        if it.kind == "ollama":
            url = self._ollama_url()
            if not url: raise DownloadError(409, "Ollama isn't running, so the model can't be removed right now.")
            async with httpx.AsyncClient(base_url=url, timeout=30, transport=self._transport, follow_redirects=False) as c:
                r = await c.request("DELETE", "/api/delete", json={"model": it.model})
                if r.status_code >= 400 and r.status_code != 404: raise DownloadError(502, f"Ollama could not remove the model (HTTP {r.status_code}).")
            self._ollama_cache = (0.0, set())
        else:
            p = self.path_of(it)
            for x in (p, p.with_name(p.name + ".part")):
                if x.is_dir(): shutil.rmtree(x, ignore_errors=True)
                elif x.exists(): x.unlink()
        self.jobs.pop(item_id, None)
        self._audit(actor="user", decision="download_deleted", detail={"item": it.id})
        return {"deleted": it.id}

    # ------------------------------------------------------------ the work
    async def _run(self, it: Item, job: Job):
        job.state = "running"
        try:
            if it.kind == "ollama": await self._ollama_pull(it, job)
            elif it.kind == "files": await self._fetch_many(it, job)
            else: await self._fetch(it, job)
            job.state, job.finished = "done", time.time()
            self._audit(actor="system", decision="download_done", detail={"item": it.id, "bytes": job.done_bytes})
        except asyncio.CancelledError:
            job.state, job.finished, job.error = "cancelled", time.time(), None
            raise
        except DownloadError as e:
            job.state, job.finished, job.error = "failed", time.time(), str(e)
        except Exception as e:
            job.state, job.finished, job.error = "failed", time.time(), f"{type(e).__name__}: {str(e)[:200]}"

    async def _ollama_pull(self, it: Item, job: Job):
        layers: dict = {}
        async with httpx.AsyncClient(base_url=self._ollama_url(), timeout=httpx.Timeout(None, connect=5), transport=self._transport, follow_redirects=False) as c:
            async with c.stream("POST", "/api/pull", json={"model": it.model, "stream": True}) as r:
                if r.status_code >= 400:
                    await r.aread(); raise DownloadError(502, f"Ollama refused the download (HTTP {r.status_code}).")
                async for line in r.aiter_lines():
                    if not line.strip(): continue
                    try: j = json.loads(line)
                    except json.JSONDecodeError: continue
                    if j.get("error"): raise DownloadError(502, f"Ollama: {str(j['error'])[:300]}")
                    job.status = str(j.get("status") or "")[:120]
                    if j.get("digest") and j.get("total"):
                        layers[j["digest"]] = (int(j.get("completed") or 0), int(j["total"]))
                        job.done_bytes = sum(a for a, _ in layers.values()); job.total_bytes = sum(b for _, b in layers.values())
                    if job.status.startswith("verifying"): job.state = "verifying"
                    if job.status == "success": break
                else:
                    if job.status != "success": raise DownloadError(502, "Ollama stopped before the model was complete. Try again to resume.")
        self._ollama_cache = (0.0, set())

    def _check_hop(self, url: str, first: bool):
        if not is_pinned_hop(url, first=first): raise DownloadError(422, f"refused a download source outside the pinned hosts ({urlsplit(url).hostname})")
        try:
            kw = {"resolver": self._resolver} if self._resolver else {}
            validate_endpoint(url, NetPolicy(allow_remote=True, offline_mode=self.offline), **kw)
        except EndpointRejected as e: raise DownloadError(422, str(e)) from e

    async def _fetch_many(self, it: Item, job: Job):
        """Several pinned files into one folder (e.g. a model's encoder, decoder, joiner and tokens). Each is verified; the folder is
        marked complete only when all are."""
        root = self.path_of(it); root.mkdir(parents=True, exist_ok=True)
        total = sum(int(f[3] or 0) for f in it.files) or None
        done_before = 0
        for url, rel, sha, size in it.files:
            dest = (root / rel).resolve()
            if not dest.is_relative_to(root.resolve()): raise DownloadError(422, "unsafe file name in the download list")
            if dest.is_file() and size and dest.stat().st_size == int(size) and (not sha or await asyncio.to_thread(_sha256, dest) == sha):
                done_before += int(size); job.done_bytes = done_before; continue                    # already have this one
            sub = Item(it.id + ":" + rel, "file", it.title, it.purpose, it.license, int(size or 0), url=url, sha256=sha, exact_size=bool(size), dest="")
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = Job(sub.id)
            task = asyncio.ensure_future(self._fetch(sub, part, target=dest))
            try:
                while not task.done():
                    job.done_bytes = done_before + part.done_bytes; job.total_bytes = total; job.status = rel
                    await asyncio.wait({task}, timeout=0.2)
                await task
            except asyncio.CancelledError:
                task.cancel(); raise
            done_before += int(size or part.done_bytes); job.done_bytes = done_before; job.total_bytes = total
        (root / ".complete").write_text(json.dumps({"item": it.id, "files": [f[1] for f in it.files], "at": time.time()}))

    async def _fetch(self, it: Item, job: Job, *, target: Path | None = None):
        target = target or self.path_of(it)
        tmp = target.with_name(target.name + (".part" if it.kind == "file" else ".download.part"))
        tmp.parent.mkdir(parents=True, exist_ok=True)
        have = tmp.stat().st_size if tmp.exists() else 0
        url = it.url
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), transport=self._transport, follow_redirects=False,
                                     headers={"User-Agent": "ArjunOS-downloader"}) as c:
            for hop in range(MAX_REDIRECTS + 1):
                self._check_hop(url, first=hop == 0)
                headers = {"Range": f"bytes={have}-"} if have else {}
                async with c.stream("GET", url, headers=headers) as r:
                    if r.status_code in (301, 302, 303, 307, 308):
                        loc = r.headers.get("location")
                        if not loc: raise DownloadError(502, "a redirect without a location")
                        url = urljoin(url, loc); continue
                    if r.status_code == 416 and have:                      # the .part is already complete (or stale): start over
                        tmp.unlink(); have = 0; raise DownloadError(409, "The partial download didn't match. Try again to start fresh.")
                    if r.status_code >= 400: raise DownloadError(502, f"the server answered HTTP {r.status_code}")
                    resumed = r.status_code == 206 and have > 0
                    if not resumed: have = 0
                    length = r.headers.get("content-length")
                    job.total_bytes = (have + int(length)) if length and length.isdigit() else (it.size or None)
                    job.done_bytes = have
                    with open(tmp, "ab" if resumed else "wb") as f:
                        async for chunk in r.aiter_bytes(CHUNK):
                            f.write(chunk); job.done_bytes += len(chunk)
                    break
            else:
                raise DownloadError(502, "too many redirects")
        job.state = "verifying"
        size = tmp.stat().st_size
        if job.total_bytes and size != job.total_bytes:
            raise DownloadError(502, f"the download is incomplete ({size} of {job.total_bytes} bytes). Try again to resume.")
        if it.sha256:
            h = await asyncio.to_thread(_sha256, tmp)
            if h != it.sha256.lower():
                tmp.unlink(); raise DownloadError(502, "the file's checksum doesn't match the published one, so it was deleted.")
        elif it.exact_size and size != it.size:
            tmp.unlink(); raise DownloadError(502, "the file's size doesn't match the published one, so it was deleted.")
        if it.kind == "file":
            os.replace(tmp, target)
        else:
            if target.exists(): shutil.rmtree(target, ignore_errors=True)
            try:
                await asyncio.to_thread(extract_archive, tmp, target)
                for rel in it.executables:
                    p = (target / rel).resolve()
                    if p.is_file() and p.is_relative_to(target.resolve()): os.chmod(p, 0o755)
                (target / ".complete").write_text(json.dumps({"item": it.id, "url": it.url, "at": time.time()}))
            except Exception:
                shutil.rmtree(target, ignore_errors=True); raise
            finally:
                tmp.unlink(missing_ok=True)


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()
