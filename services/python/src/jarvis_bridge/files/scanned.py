"""Scanned PDFs: pages without selectable text are turned into page pictures and read by a vision model that runs on this Mac.

  * no PDF renderer is needed: a scanned page is (almost always) one embedded picture, which pypdf hands out as-is; the largest picture
    on the page is used, downscaled with Pillow to at most MAX_DIM pixels and re-encoded as JPEG;
  * bounded: at most `max_pages` pages and MAX_TOTAL_B64 characters of pictures per file, so a 400-page scan cannot exhaust memory;
  * the model only ever sees the page picture plus a fixed transcription instruction; what it returns is treated as file text
    (untrusted, fenced by the chat layer like any attachment).
"""
from __future__ import annotations
import base64, io
from dataclasses import dataclass, field

MAX_DIM = 1600
MAX_TOTAL_B64 = 24_000_000
MIN_TEXT_CHARS = 40             # a page with less selectable text than this counts as scanned (a page number alone is not text)
OCR_PROMPT = ("Transcribe all of the text on this page exactly as written, top to bottom, keeping line breaks and table rows. "
              "Output only the text. If the page has no text, output nothing.")


@dataclass
class ScannedPages:
    total: int = 0                                   # pages in the file
    text_pages: int = 0                              # pages that already had selectable text
    images: list = field(default_factory=list)       # [(page number, base64 JPEG)] for pages without text
    skipped: int = 0                                 # scanned pages past the limit
    no_picture: int = 0                              # pages with neither text nor a picture (blank, or vector drawings)


MAX_RAW_JPEG = 8_000_000        # without Pillow a scanned JPEG is passed on as it is (no downscaling); bigger ones are skipped


def _have_pillow() -> bool:
    try:
        import PIL.Image  # noqa: F401
        return True
    except Exception:
        return False


def _jpeg_b64(raw: bytes) -> str | None:
    """Any picture Pillow can open -> a downscaled JPEG (base64). None without Pillow or for an unreadable picture."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        im.load()
        if im.mode not in ("RGB", "L"): im = im.convert("RGB")
        im.thumbnail((MAX_DIM, MAX_DIM))
        out = io.BytesIO(); im.save(out, "JPEG", quality=82, optimize=True)
        return base64.b64encode(out.getvalue()).decode()
    except Exception:
        return None


def _filters(obj) -> list:
    f = obj.get("/Filter")
    if f is None: return []
    return [str(x) for x in f] if isinstance(f, (list, tuple)) else [str(f)]


def _largest_picture(page) -> str | None:
    """The page's largest embedded picture as base64 JPEG. JPEG streams (what scanners write) work without Pillow;
    other encodings (fax, JBIG2, raw pixels) need Pillow."""
    best = None
    try:
        res = page.get("/Resources"); res = res.get_object() if res is not None else {}
        xo = res.get("/XObject") if res else None; xo = xo.get_object() if xo is not None else {}
        for name in list(xo.keys()):
            obj = xo[name].get_object()
            if obj.get("/Subtype") != "/Image": continue
            area = int(obj.get("/Width", 0) or 0) * int(obj.get("/Height", 0) or 0)
            if best is None or area > best[0]: best = (area, name, obj)
    except Exception:
        return None
    if best is None: return None
    _, name, obj = best
    if _filters(obj) == ["/DCTDecode"]:
        try: raw = obj.get_data()
        except Exception: raw = getattr(obj, "_data", b"")
        if raw[:2] == b"\xff\xd8":
            return _jpeg_b64(raw) or (base64.b64encode(raw).decode() if len(raw) <= MAX_RAW_JPEG else None)
    if not _have_pillow(): return None
    try:
        for img in page.images:                                  # pypdf decodes the other encodings through Pillow
            if img.name.lstrip("/").split(".")[0] == str(name).lstrip("/"): return _jpeg_b64(img.data)
    except Exception:
        return None
    return None


def scanned_pages(data: bytes, *, max_pages: int = 20, start: int = 0) -> ScannedPages:
    """Pictures of the pages that have no selectable text (in page order), up to `max_pages` of them."""
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted and not reader.decrypt(""): return ScannedPages()
    out = ScannedPages(total=len(reader.pages))
    budget = MAX_TOTAL_B64
    for i, page in enumerate(reader.pages[start:], start + 1):
        try: txt = (page.extract_text() or "").strip()
        except Exception: txt = ""
        if len(txt) >= MIN_TEXT_CHARS: out.text_pages += 1; continue
        if len(out.images) >= max_pages or budget <= 0: out.skipped += 1; continue
        b64 = _largest_picture(page)
        if not b64: out.no_picture += 1; continue
        budget -= len(b64)
        out.images.append((i, b64))
    return out


def pick_vision_model(rows: list, preferred: str = "") -> str | None:
    """rows: orchestration ModelRow-like objects (ref, size_bytes, vision, chat). The chosen ref if it can see, else the smallest local vision model."""
    ok = [r for r in rows if getattr(r, "vision", None) is True and getattr(r, "chat", True)]
    if preferred:
        hit = next((r for r in ok if r.ref == preferred), None)
        if hit: return hit.ref
    if not ok: return None
    return sorted(ok, key=lambda r: (getattr(r, "size_bytes", None) or 1 << 62, r.ref))[0].ref


async def transcribe(pages: list, ask) -> tuple[str, int]:
    """pages: [(page number, base64 JPEG)]; ask(prompt, image_b64) -> text. Returns ("--- Page n ---\\ntext" blocks, pages that produced text)."""
    blocks, ok = [], 0
    for n, b64 in pages:
        try: text = (await ask(OCR_PROMPT, b64) or "").strip()
        except Exception: text = ""
        if text.startswith("```"): text = text.strip("`").split("\n", 1)[-1].strip()    # some models wrap the page in a code fence
        if text: ok += 1; blocks.append(f"--- Page {n} (read from the scan) ---\n{text}")
    return "\n\n".join(blocks), ok
