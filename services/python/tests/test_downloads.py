"""The consent-gated download manager. Every network call is mocked: no test downloads anything real."""
import asyncio, hashlib, io, ipaddress, json, tarfile, zipfile, httpx, pytest
from jarvis_bridge.downloads.manager import DownloadManager, DownloadError, Item, is_pinned_hop, extract_archive
from jarvis_bridge.downloads.catalog import CATALOG

PUBLIC = lambda h: [ipaddress.ip_address("18.244.202.60")]          # pretend DNS: every pinned host is a public address
BODY = b"x" * 200_000
SHA = hashlib.sha256(BODY).hexdigest()
HF = "https://huggingface.co/org/repo/resolve/main/model.bin"


def mgr(tmp_path, handler, items, **kw):
    audit = []
    m = DownloadManager(tmp_path / "models", items, transport=httpx.MockTransport(handler), resolver=PUBLIC,
                        audit=lambda **k: audit.append(k), **kw)
    return m, audit


def file_server(body=BODY, *, redirect_to=None, fail_after=None, calls=None):
    def h(req: httpx.Request):
        if calls is not None: calls.append((str(req.url), req.headers.get("range")))
        if req.url.host == "huggingface.co" and redirect_to: return httpx.Response(302, headers={"location": redirect_to})
        start = int(req.headers["range"].split("=")[1].rstrip("-")) if req.headers.get("range") else 0
        data = body[start:]
        if fail_after is not None and not start: data = data[:fail_after]           # first attempt: the connection drops
        headers = {"content-length": str(len(body) - start)}
        return httpx.Response(206 if start else 200, content=data, headers=headers)
    return h


def test_pinned_hosts():
    assert is_pinned_hop(HF, first=True)
    assert is_pinned_hop("https://github.com/o/r/releases/download/v1/x.tar.gz", first=True)
    assert not is_pinned_hop("https://github.com/o/r/archive/main.zip", first=True)               # releases only
    assert not is_pinned_hop("http://huggingface.co/x", first=True)                              # https only
    assert not is_pinned_hop("https://evil.example.com/x", first=True)
    assert not is_pinned_hop("https://cdn-lfs.huggingface.co/x", first=True)                     # a CDN is fine as a redirect hop, not as a start
    assert is_pinned_hop("https://cdn-lfs.huggingface.co/x", first=False) and is_pinned_hop("https://cas-bridge.xethub.hf.co/x", first=False)
    assert is_pinned_hop("https://release-assets.githubusercontent.com/x", first=False)
    assert not is_pinned_hop("https://huggingface.co.evil.com/x", first=False)
    assert all(i.license and i.size > 0 for i in CATALOG)                                         # every item says what it is


async def test_consent_offline_and_unknown(tmp_path):
    it = Item("t.file", "file", "Test", "test", "MIT", len(BODY), url=HF, sha256=SHA, dest="t/model.bin")
    m, audit = mgr(tmp_path, file_server(), [it])
    with pytest.raises(DownloadError) as e: m.start("t.file", consent=False)
    assert e.value.status == 400 and not audit
    with pytest.raises(DownloadError) as e: m.start("nope", consent=True)
    assert e.value.status == 404
    off, _ = mgr(tmp_path, file_server(), [it], offline=True)
    with pytest.raises(DownloadError) as e: off.start("t.file", consent=True)
    assert e.value.status == 403


async def test_file_download_redirect_checksum_and_delete(tmp_path):
    calls = []
    it = Item("t.file", "file", "Test", "test", "MIT", len(BODY), url=HF, sha256=SHA, dest="t/model.bin")
    m, audit = mgr(tmp_path, file_server(redirect_to="https://cdn-lfs.huggingface.co/blob", calls=calls), [it])
    m.start("t.file", consent=True); j = await m.wait("t.file")
    assert j.state == "done" and j.done_bytes == len(BODY) and (tmp_path / "models/t/model.bin").read_bytes() == BODY
    assert [c[0].split("/")[2] for c in calls] == ["huggingface.co", "cdn-lfs.huggingface.co"]
    v = await m.view(); assert v["items"][0]["installed"] and v["items"][0]["license"] == "MIT"
    assert [a["decision"] for a in audit] == ["download_started", "download_done"]
    await m.delete("t.file"); assert not (tmp_path / "models/t/model.bin").exists() and audit[-1]["decision"] == "download_deleted"


async def test_redirect_off_the_pinned_hosts_is_refused(tmp_path):
    it = Item("t.file", "file", "Test", "test", "MIT", len(BODY), url=HF, dest="m.bin")
    m, _ = mgr(tmp_path, file_server(redirect_to="https://evil.example.com/blob"), [it])
    m.start("t.file", consent=True); j = await m.wait("t.file")
    assert j.state == "failed" and "pinned" in j.error and not (tmp_path / "models/m.bin").exists()
    private = DownloadManager(tmp_path / "m2", [it], transport=httpx.MockTransport(file_server()), resolver=lambda h: [ipaddress.ip_address("10.0.0.2")])
    private.start("t.file", consent=True); j = await private.wait("t.file")
    assert j.state == "failed"                                                                    # DNS that points inside the network is refused


async def test_bad_checksum_deletes_and_resume_after_a_drop(tmp_path):
    bad = Item("t.bad", "file", "Bad", "test", "MIT", len(BODY), url=HF, sha256="0" * 64, dest="bad.bin")
    m, _ = mgr(tmp_path, file_server(), [bad])
    m.start("t.bad", consent=True); j = await m.wait("t.bad")
    assert j.state == "failed" and "checksum" in j.error and not list((tmp_path / "models").glob("bad.bin*"))
    calls = []
    it = Item("t.file", "file", "Test", "test", "MIT", len(BODY), url=HF, sha256=SHA, dest="r.bin")
    m, _ = mgr(tmp_path, file_server(fail_after=50_000, calls=calls), [it])
    m.start("t.file", consent=True); j = await m.wait("t.file")
    assert j.state == "failed" and "incomplete" in j.error and (tmp_path / "models/r.bin.part").stat().st_size == 50_000
    m.start("t.file", consent=True); j = await m.wait("t.file")                                    # retry resumes with a Range request
    assert j.state == "done" and calls[-1][1] == "bytes=50000-" and (tmp_path / "models/r.bin").read_bytes() == BODY


async def test_cancel_keeps_the_partial_file(tmp_path):
    gate = asyncio.Event()
    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield BODY[:1000]; await gate.wait(); yield BODY[1000:]
    def h(req): return httpx.Response(200, stream=Slow(), headers={"content-length": str(len(BODY))})
    it = Item("t.file", "file", "Test", "test", "MIT", len(BODY), url=HF, dest="c.bin")
    m, _ = mgr(tmp_path, h, [it])
    m.start("t.file", consent=True)
    for _ in range(50):
        await asyncio.sleep(0.01)
        if m.jobs["t.file"].done_bytes: break
    assert m.cancel("t.file"); j = await m.wait("t.file")
    assert j.state == "cancelled" and (tmp_path / "models/c.bin.part").exists()


def _tar(members: dict, *, link=False) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in members.items():
            ti = tarfile.TarInfo(name); ti.size = len(data); ti.mode = 0o644; t.addfile(ti, io.BytesIO(data))
        if link:
            ti = tarfile.TarInfo("bad"); ti.type = tarfile.SYMTYPE; ti.linkname = "/etc/passwd"; t.addfile(ti)
    return buf.getvalue()


async def test_archive_unpack_executables_and_path_checks(tmp_path):
    blob = _tar({"piper/piper": b"#!/bin/sh\necho hi\n", "piper/lib.dylib": b"lib"})
    url = "https://github.com/o/r/releases/download/v1/piper.tar.gz"
    it = Item("t.arc", "archive", "Tool", "test", "MIT", len(blob), url=url, sha256=hashlib.sha256(blob).hexdigest(), dest="tools/piper", executables=("piper/piper",))
    m, _ = mgr(tmp_path, lambda r: httpx.Response(200, content=blob, headers={"content-length": str(len(blob))}), [it])
    m.start("t.arc", consent=True); j = await m.wait("t.arc")
    exe = tmp_path / "models/tools/piper/piper/piper"
    assert j.state == "done" and exe.read_bytes().startswith(b"#!") and exe.stat().st_mode & 0o111 and await m.installed(it)
    for bad in (_tar({"../escape": b"x"}), _tar({"ok": b"x"}, link=True)):
        p = tmp_path / "bad.tgz"; p.write_bytes(bad)
        with pytest.raises(DownloadError): extract_archive(p, tmp_path / "out")
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w") as z: z.writestr("/abs", "x")
    (tmp_path / "bad.zip").write_bytes(zb.getvalue())
    with pytest.raises(DownloadError): extract_archive(tmp_path / "bad.zip", tmp_path / "out2")
    newer = Item("t.arc", "archive", "Tool", "test", "MIT", len(blob), url=url.replace("/v1/", "/v2/"), sha256=it.sha256, dest="tools/piper")
    m2, _ = mgr(tmp_path, lambda r: httpx.Response(404), [newer])
    assert not await m2.installed(newer)                                     # unpacked from an older pin: offered again


async def test_ollama_pull_progress_and_delete(tmp_path):
    seen = []
    def h(req: httpx.Request):
        seen.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        if req.url.path == "/api/pull":
            lines = [{"status": "pulling manifest"}, {"status": "pulling abc", "digest": "sha256:abc", "total": 100, "completed": 40},
                     {"status": "pulling abc", "digest": "sha256:abc", "total": 100, "completed": 100}, {"status": "verifying sha256 digest"}, {"status": "success"}]
            return httpx.Response(200, content="\n".join(json.dumps(l) for l in lines).encode())
        if req.url.path == "/api/tags": return httpx.Response(200, json={"models": [{"model": "nomic-embed-text:latest"}] if any(s[1] == "/api/pull" for s in seen) else []})
        if req.url.path == "/api/delete": return httpx.Response(200, json={})
        return httpx.Response(404)
    item = next(i for i in CATALOG if i.id == "ollama.nomic-embed-text")
    m, _ = mgr(tmp_path, h, [item], ollama_url=lambda: "http://127.0.0.1:11434")
    assert not await m.installed(item)
    m.start(item.id, consent=True); j = await m.wait(item.id)
    assert j.state == "done" and j.done_bytes == j.total_bytes == 100 and await m.installed(item)
    assert ("POST", "/api/pull", {"model": "nomic-embed-text", "stream": True}) in seen
    await m.delete(item.id); assert ("DELETE", "/api/delete", {"model": "nomic-embed-text"}) in seen
    no, _ = mgr(tmp_path, h, [item])                                                              # no Ollama running
    with pytest.raises(DownloadError) as e: no.start(item.id, consent=True)
    assert e.value.status == 409


async def test_ollama_error_line_fails_the_job(tmp_path):
    def h(req): return httpx.Response(200, content=b'{"status":"pulling manifest"}\n{"error":"pull model manifest: file does not exist"}\n')
    item = next(i for i in CATALOG if i.id == "ollama.nomic-embed-text")
    m, _ = mgr(tmp_path, h, [item], ollama_url=lambda: "http://127.0.0.1:11434")
    m.start(item.id, consent=True); j = await m.wait(item.id)
    assert j.state == "failed" and "does not exist" in j.error


async def test_api_routes(tmp_path):
    from test_api import Env
    from mockservers import free_port
    e = Env(tmp_path, free_port())
    async with e.client() as c:
        v = (await c.get("/v1/downloads")).json()
        assert any(i["id"] == "ollama.nomic-embed-text" and i["license"] == "Apache-2.0" for i in v["items"]) and v["offline"] is False
        assert (await c.post("/v1/downloads/ollama.nomic-embed-text/start", json={})).status_code == 400            # no consent
        assert (await c.post("/v1/downloads/ollama.nomic-embed-text/start", json={"consent": True})).status_code == 409  # no Ollama
        assert (await c.post("/v1/downloads/nope/start", json={"consent": True})).status_code == 404
    off = Env(tmp_path / "off", free_port(), offline=True)
    async with off.client() as c:
        assert (await c.post("/v1/downloads/ollama.nomic-embed-text/start", json={"consent": True})).status_code == 403
