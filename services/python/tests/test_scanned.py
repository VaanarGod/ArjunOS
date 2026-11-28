"""Scanned PDFs: page pictures out of image-only pages, a local vision model reads them (chat uploads and knowledge folders)."""
import base64, io, json
import pytest
from jarvis_bridge.files.scanned import scanned_pages, pick_vision_model, transcribe, OCR_PROMPT
from jarvis_bridge.downloads.catalog import recommend_vision, CATALOG
from jarvis_bridge.orchestration.resources import ModelRow
from jarvis_bridge.knowledge.files import FilesSource
from jarvis_bridge.knowledge.models import Artifact, Bucket, Candidate, Connector
from jarvis_bridge.knowledge.cyclestore import CycleStore
from jarvis_bridge.knowledge.runner import RunOptions, run
from test_extract import make_pdf
from mockservers import serve, fake_ollama

GB = 1_000_000_000


# A 16x16 JPEG (made once with macOS sips) so the tests need neither Pillow nor a scanner.
JPEG = base64.b64decode("/9j/4AAQSkZJRgABAQAASABIAAD/4QBMRXhpZgAATU0AKgAAAAgAAYdpAAQAAAABAAAAGgAAAAAAA6ABAAMAAAABAAEAAKACAAQAAAABAAAAEKADAAQAAAABAAAAEAAAAAD/7QA4UGhvdG9zaG9wIDMuMAA4QklNBAQAAAAAAAA4QklNBCUAAAAAABDUHYzZjwCyBOmACZjs+EJ+/8AAEQgAEAAQAwEiAAIRAQMRAf/EAB8AAAEFAQEBAQEBAAAAAAAAAAABAgMEBQYHCAkKC//EALUQAAIBAwMCBAMFBQQEAAABfQECAwAEEQUSITFBBhNRYQcicRQygZGhCCNCscEVUtHwJDNicoIJChYXGBkaJSYnKCkqNDU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6g4SFhoeIiYqSk5SVlpeYmZqio6Slpqeoqaqys7S1tre4ubrCw8TFxsfIycrS09TV1tfY2drh4uPk5ebn6Onq8fLz9PX29/j5+v/EAB8BAAMBAQEBAQEBAQEAAAAAAAABAgMEBQYHCAkKC//EALURAAIBAgQEAwQHBQQEAAECdwABAgMRBAUhMQYSQVEHYXETIjKBCBRCkaGxwQkjM1LwFWJy0QoWJDThJfEXGBkaJicoKSo1Njc4OTpDREVGR0hJSlNUVVZXWFlaY2RlZmdoaWpzdHV2d3h5eoKDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uLj5OXm5+jp6vLz9PX29/j5+v/bAEMAAgICAgICAwICAwUDAwMFBgUFBQUGCAYGBgYGCAoICAgICAgKCgoKCgoKCgwMDAwMDA4ODg4ODw8PDw8PDw8PD//bAEMBAgICBAQEBwQEBxALCQsQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEP/dAAQAAf/aAAwDAQACEQMRAD8Ab/yhc/6rF/wuL/uXv7O/4R7/AMGHn+f/AGj/ANM9nl/x7/lP+ULn/VYv+Fxf9y9/Z3/CPf8Agw8/z/7R/wCmezy/49/yn/KFz/qsX/C4v+5e/s7/AIR7/wAGHn+f/aP/AEz2eX/Hv+U/5Quf9Vi/4XF/3L39nf8ACPf+DDz/AD/7R/6Z7PL/AI9/ygH/2Q==")


def scan_pdf(pages=2, jpeg=JPEG) -> bytes:
    """A PDF whose pages are only pictures (what a scanner makes): one DCTDecode (JPEG) image per page, no selectable text."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    kids = []
    for i in range(pages):
        pg, content, img = 3 + 3 * i, 4 + 3 * i, 5 + 3 * i
        kids.append(f"{pg} 0 R")
        objs[pg] = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /XObject << /Im1 {img} 0 R >> >> /Contents {content} 0 R >>".encode()
        draw = b"q 600 0 0 800 0 0 cm /Im1 Do Q"
        objs[content] = b"<< /Length %d >>\nstream\n" % len(draw) + draw + b"\nendstream"
        objs[img] = (b"<< /Type /XObject /Subtype /Image /Width 16 /Height 16 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % len(jpeg)
                     + jpeg + b"\nendstream")
    objs[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {pages} >>".encode()
    out, offsets = bytearray(b"%PDF-1.4\n"), {}
    for n in sorted(objs):
        offsets[n] = len(out); out += b"%d 0 obj\n" % n + objs[n] + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % offsets[n] for n in sorted(objs))
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def test_scanned_pages_finds_picture_pages_and_respects_limits():
    sp = scanned_pages(scan_pdf(3), max_pages=2)
    assert sp.total == 3 and len(sp.images) == 2 and sp.skipped == 1 and sp.text_pages == 0
    assert [n for n, _ in sp.images] == [1, 2]
    assert base64.b64decode(sp.images[0][1])[:2] == b"\xff\xd8"                               # a JPEG the model can read
    text = scanned_pages(make_pdf([["A page with plenty of real selectable text on it, more than forty characters long."]]))
    assert text.total == 1 and text.text_pages == 1 and not text.images
    blank = scanned_pages(make_pdf([[""]])); assert blank.no_picture == 1 and not blank.images


def test_big_jpegs_are_downscaled_with_pillow_or_skipped_without(monkeypatch):
    import jarvis_bridge.files.scanned as sc
    monkeypatch.setattr(sc, "MAX_RAW_JPEG", 100)                                              # pretend the page picture is huge
    sp = scanned_pages(scan_pdf(1))
    if sc._have_pillow(): assert len(sp.images) == 1                                         # re-encoded smaller
    else: assert sp.no_picture == 1 and not sp.images                                       # never sends an unbounded picture


def test_pick_vision_model_and_offer():
    rows = [ModelRow("e|llama3.2:3b", "llama3.2:3b", 2 * GB, 3, False), ModelRow("e|qwen2.5vl:7b", "qwen2.5vl:7b", 6 * GB, 7, True),
            ModelRow("e|gemma3:4b", "gemma3:4b", 3 * GB, 4, True), ModelRow("e|unknown", "unknown", 1, 1, None)]
    assert pick_vision_model(rows) == "e|gemma3:4b"                                       # smallest model that can see; unknown vision never counts
    assert pick_vision_model(rows, "e|qwen2.5vl:7b") == "e|qwen2.5vl:7b"
    assert pick_vision_model(rows, "e|llama3.2:3b") == "e|gemma3:4b"                      # a chosen model that cannot see is ignored
    assert pick_vision_model(rows[:1]) is None
    assert recommend_vision(12 * GB, 32 * GB) == "ollama.qwen2.5vl-7b" and recommend_vision(4 * GB, 8 * GB) == "ollama.qwen2.5vl-3b"
    assert recommend_vision(None) == "ollama.qwen2.5vl-3b"
    ids = {i.id for i in CATALOG if i.purpose == "vision"}
    assert {"ollama.qwen2.5vl-7b", "ollama.qwen2.5vl-3b"} <= ids and all(i.license for i in CATALOG if i.purpose == "vision")


async def test_transcribe_pages_and_strips_code_fences():
    seen = []
    async def ask(prompt, img):
        seen.append((prompt, img))
        return {"a": "```\nInvoice 42\nTotal: 10 EUR\n```", "b": "", "c": "Page three"}[img]
    text, ok = await transcribe([(1, "a"), (2, "b"), (3, "c")], ask)
    assert ok == 2 and "--- Page 1 (read from the scan) ---\nInvoice 42\nTotal: 10 EUR" in text and "Page three" in text and "```" not in text
    assert all(p == OCR_PROMPT for p, _ in seen)


async def test_files_ocr_route_and_vision_status(tmp_path):
    from test_api import Env
    fo = fake_ollama(models=("llama3.2:3b", "llava:7b"))
    with serve(fo) as p:
        e = Env(tmp_path, p)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            st = (await c.get("/v1/vision/status")).json()
            assert st["model"].endswith("|llava:7b") and st["offer"] is None and st["mode"] == "auto"
            r = await c.post("/v1/files/ocr", content=scan_pdf(2), headers={"X-Filename": "scan.pdf"})
            assert r.status_code == 200, r.text
            j = r.json()
            assert j["pages_scanned"] == 2 and j["pages_read"] == 2 and "Hello from mock Ollama" in j["text"] and j["model"].endswith("|llava:7b")
            ocr_calls = [b for b in fo.state.s["chats"] if b["messages"][0].get("images")]
            assert len(ocr_calls) == 2 and ocr_calls[0]["model"] == "llava:7b" and ocr_calls[0]["options"]["temperature"] == 0
            assert (await c.post("/v1/files/ocr", content=b"hello", headers={"X-Filename": "a.txt"})).status_code == 415
            await c.put("/v1/settings", json={"ocr_mode": "off"})
            assert (await c.post("/v1/files/ocr", content=scan_pdf(1), headers={"X-Filename": "scan.pdf"})).status_code == 409
            assert (await c.get("/v1/vision/status")).json()["model"] is None
            assert (await c.put("/v1/settings", json={"ocr_max_pages": 0})).status_code == 422
    with serve(fake_ollama(models=("llama3.2:3b",))) as p:
        e = Env(tmp_path / "b", p)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            st = (await c.get("/v1/vision/status")).json()
            assert st["model"] is None and st["offer"] in ("ollama.qwen2.5vl-7b", "ollama.qwen2.5vl-3b")     # offered by free memory
            r = await c.post("/v1/files/ocr", content=scan_pdf(1), headers={"X-Filename": "scan.pdf"})
            assert r.status_code == 409 and "No vision model" in r.json()["detail"]


def test_knowledge_files_source_hands_scans_to_the_runner(tmp_path):
    d = tmp_path / "Docs"; d.mkdir(); (d / "scan.pdf").write_bytes(scan_pdf(5))
    src = FilesSource(d, "Docs", root_id="custom:docs")
    (key, cand), = [it for b in src.buckets() for it in b.items]
    art = src.load(cand)
    assert art.text == "" and len(art.images) == 3                                          # the knowledge reader's 3-page limit holds for scans too


async def test_runner_reads_scans_with_the_ocr_hook():
    class Scan(Connector):
        kind = "file"; health = {}
        def buckets(self, since=None):
            c = Candidate("file:/x/scan.pdf", "file", 1.7e9, {"path": "/x/scan.pdf", "folder": "Docs", "name": "scan.pdf", "displayPath": "~/Docs/scan.pdf", "created": "Jan 01, 2026"})
            return [Bucket("file:docs", [((1.0, ""), c)])]
        def load(self, cand): return Artifact(cand, "", [(1, "img")])
    prompts = []
    async def gen(prompt, json=True):
        prompts.append(prompt); return '{"summary": "A scanned invoice.", "title": "Invoice", "junk": false}'
    async def ocr(pages):
        assert pages == [(1, "img")]; return "INVOICE 42 total 10 EUR"
    res = await run([Scan()], CycleStore(), gen, RunOptions(retry_delay=0, ocr=ocr))
    assert res.progress.survivors == 1 and "INVOICE 42" in prompts[0]
    prompts.clear()
    await run([Scan()], CycleStore(), gen, RunOptions(retry_delay=0))                         # no vision model: the scan is judged on its (empty) text
    assert "INVOICE 42" not in prompts[0]
