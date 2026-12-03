# SPDX-License-Identifier: AGPL-3.0-only
"""Turn raw RFC 822 bytes into what a mail app shows: decoded headers, a clean preview line, the plain text and a
sanitized copy of the HTML part (scripts, frames, forms and event handlers removed; inline cid: images embedded).

The app renders the HTML in a web view with JavaScript off and a Content-Security-Policy that blocks remote content
until the person asks for it, so this sanitizer is the first of two fences, not the only one."""
from __future__ import annotations
import base64, binascii, email, email.utils, html, quopri, re
from html.parser import HTMLParser
from .odysseus import _decode_header

MAX_HTML = 1_500_000
MAX_CID_BYTES = 2_000_000
MAX_CID_TOTAL = 8_000_000
SNIPPET = 220

# ---------- decoding ----------

_CHARSET_ALIASES = {"gb2312": "gb18030", "gbk": "gb18030", "ks_c_5601-1987": "cp949", "unknown-8bit": "utf-8",
                    "x-unknown": "utf-8", "iso-8859-8-i": "iso-8859-8", "windows-874": "cp874", "ascii": "utf-8", "us-ascii": "utf-8"}


def _payload_bytes(part) -> bytes:
    """Content-Transfer-Encoding decoded by hand, so a cut-off base64 or quoted-printable body (list previews fetch only
    the first bytes of each message) still yields its readable start instead of nothing or raw transfer encoding."""
    raw = part.get_payload(decode=False)
    if isinstance(raw, list): return b""
    if isinstance(raw, str): data = raw.encode("ascii", errors="surrogateescape") if raw.isascii() else raw.encode("utf-8", errors="replace")
    else: data = raw or b""
    cte = (part.get("Content-Transfer-Encoding") or "").strip().lower()
    if cte == "base64":
        s = re.sub(rb"[^A-Za-z0-9+/]", b"", data.split(b"=")[0] if b"=" in data.rstrip(b"=\r\n \t") else data)
        if len(s) % 4 == 1: s = s[:-1]
        s += b"=" * (-len(s) % 4)
        try: return base64.b64decode(s)
        except (binascii.Error, ValueError): return b""
    if cte == "quoted-printable":
        try: return quopri.decodestring(data)
        except Exception: return data
    return data


def _text_of(part) -> str:
    data = _payload_bytes(part)
    cs = (part.get_content_charset() or "").lower()
    for c in (_CHARSET_ALIASES.get(cs, cs), "utf-8", "cp1252"):
        if not c: continue
        try: return data.decode(c).replace("\r\n", "\n")
        except (LookupError, UnicodeDecodeError): continue
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


def _is_attachment(part) -> bool:
    cd = (part.get_content_disposition() or "").lower()
    if cd == "attachment": return True
    return bool(part.get_filename()) and not part.get_content_type().startswith("text/")


# ---------- HTML to text ----------

_INVISIBLE = re.compile("[­͏؜ᅟᅠ឴឵᠎​-‏‪-‮⁠-⁤⁪-⁯ㅤ﻿ﾠ]")


# A tag, reading quoted attribute values whole: alt="Check out >" must not end the tag early.
_TAG = re.compile(r"""<[A-Za-z/!?](?:[^>"']|"[^"]*"|'[^']*')*>""")


def html_to_text(t: str) -> str:
    t = re.sub(r"(?is)<!--.*?-->", "", t)
    t = re.sub(r"(?is)<(script|style|head|title|noscript|template|svg)\b[^>]*>.*?</\1\s*>", "", t)
    t = re.sub(r"(?i)<br\s*/?>", "\n", t)
    t = re.sub(r"(?i)</(?:p|div|li|tr|h[1-6]|table|blockquote|section|article)\s*>", "\n", t)
    t = re.sub(r"(?i)<li\b[^>]*>", "• ", t)
    t = re.sub(r"<[A-Za-z/!][^<>]*$", "", _TAG.sub("", t))           # a tag cut off where a preview stops
    t = html.unescape(t)
    t = _INVISIBLE.sub("", t).replace(" ", " ")
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def snippet_of(text: str) -> str:
    """One readable line: no quoted replies, no leftover MIME or URL clutter, no invisible preheader padding."""
    lines = []
    for ln in _INVISIBLE.sub("", text).splitlines():
        s = ln.strip()
        if not s or s.startswith(">"): continue
        if re.match(r"(?i)^(on .{4,120} wrote:|-{2,}\s*original message|from: .+@)", s): break
        if re.match(r"(?i)^(--[-=_A-Za-z0-9.]{6,}|content-(type|transfer-encoding|disposition):|mime-version:)", s): continue
        lines.append(s)
        if sum(len(x) for x in lines) > SNIPPET * 2: break
    s = re.sub(r"https?://\S{40,}", "", " ".join(lines))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:SNIPPET].rstrip() + ("…" if len(s) > SNIPPET else "")


# ---------- HTML sanitizer ----------

_KEEP = {"a", "abbr", "address", "article", "aside", "b", "bdi", "bdo", "big", "blockquote", "br", "caption", "center", "cite",
         "code", "col", "colgroup", "dd", "del", "details", "dfn", "div", "dl", "dt", "em", "figcaption", "figure", "font",
         "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "i", "img", "ins", "kbd", "label", "li", "main", "mark",
         "nav", "ol", "p", "pre", "q", "s", "samp", "section", "small", "span", "strike", "strong", "sub", "summary", "sup",
         "table", "tbody", "td", "tfoot", "th", "thead", "time", "tr", "tt", "u", "ul", "var", "wbr", "style"}
_DROP_WITH_CONTENT = {"script", "iframe", "frame", "frameset", "object", "embed", "applet", "noscript", "template", "title",
                      "svg", "math", "canvas", "audio", "video", "select", "textarea", "button", "head_title"}
_VOID = {"br", "col", "hr", "img", "wbr"}
_ATTRS = {"align", "alt", "bgcolor", "border", "cellpadding", "cellspacing", "class", "color", "colspan", "dir", "face",
          "height", "lang", "rowspan", "size", "span", "start", "style", "summary", "title", "type", "valign", "width",
          "background", "datetime", "abbr", "scope", "headers", "nowrap"}
_URL_ATTRS = {"href", "src", "background"}
_SAFE_HREF = re.compile(r"(?i)^(https?:|mailto:|tel:|#)")
_SAFE_DATA_IMG = re.compile(r"(?i)^data:image/(png|gif|jpe?g|webp|bmp);base64,[A-Za-z0-9+/=\s]+$")
_BAD_CSS = re.compile(r"(?i)(expression\s*\(|javascript:|vbscript:|behavior\s*:|-moz-binding|@import)")


def _clean_css(css: str) -> str:
    return _BAD_CSS.sub("/* removed */", css).replace("<", "\\3C ")


class _Sanitizer(HTMLParser):
    def __init__(self, cids: dict[str, str]):
        super().__init__(convert_charrefs=True)
        self.cids, self.out, self.stack, self.skip, self.remote = cids, [], [], 0, False

    def _url(self, tag: str, name: str, v: str) -> str | None:
        v = v.strip()
        if v.lower().startswith("cid:"):
            return self.cids.get(v[4:].strip("<>").lower())
        if name == "href": return v if _SAFE_HREF.match(v) else None
        if _SAFE_DATA_IMG.match(v): return v
        if re.match(r"(?i)^https?://", v) or v.startswith("//"):
            self.remote = True
            return "https:" + v if v.startswith("//") else v
        return None

    def handle_starttag(self, tag, attrs, closing=False):
        if self.skip:
            if tag in _DROP_WITH_CONTENT and not closing: self.skip += 1
            return
        if tag in _DROP_WITH_CONTENT:
            if not closing: self.skip = 1
            return
        if tag not in _KEEP: return                     # html, head, body, meta, link, form, input, base...: tag dropped, text kept
        kept = []
        for name, val in attrs:
            name = (name or "").lower(); val = val or ""
            if name.startswith("on") or name in ("srcset", "formaction", "xmlns"): continue
            if name in _URL_ATTRS:
                if (name == "href" and tag != "a") or (name == "src" and tag != "img"): continue
                u = self._url(tag, name, val)
                if u is None: continue
                kept.append((name, u))
            elif name in _ATTRS:
                kept.append((name, _clean_css(val) if name == "style" else val))
        if tag == "a": kept.append(("rel", "noopener noreferrer"))
        self.out.append("<" + tag + "".join(f' {n}="{html.escape(v, quote=True)}"' for n, v in kept) + ">")
        if tag not in _VOID and not closing: self.stack.append(tag)

    def handle_startendtag(self, tag, attrs): self.handle_starttag(tag, attrs, closing=tag in _VOID)

    def handle_endtag(self, tag):
        if self.skip:
            if tag in _DROP_WITH_CONTENT: self.skip -= 1
            return
        if tag not in self.stack: return
        while self.stack:
            t = self.stack.pop(); self.out.append(f"</{t}>")
            if t == tag: break

    def handle_data(self, data):
        if self.skip: return
        if self.stack and self.stack[-1] == "style": self.out.append(_clean_css(data))
        else: self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        while self.stack: self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def sanitize_html(raw: str, cids: dict[str, str] | None = None) -> tuple[str, bool]:
    """Returns (clean HTML, whether it refers to remote images or styles the viewer would have to load)."""
    raw = re.sub(r"(?is)<!--.*?-->", "", raw[:MAX_HTML])
    raw = re.sub(r"(?is)<title\b[^>]*>.*?</title\s*>", "", raw)
    s = _Sanitizer(cids or {})
    try: s.feed(raw); s.close()
    except Exception: return "", False
    return s.result(), s.remote


# ---------- whole messages ----------

def _addr(header: str) -> tuple[str, str]:
    name, addr = email.utils.parseaddr(header or "")
    if not name and addr: name = addr.split("@")[0]
    return name or header, addr


def parse(raw: bytes, *, full: bool = True) -> dict:
    """Headers, plain text, a preview snippet and (when full) sanitized HTML with inline images and attachments."""
    msg = email.message_from_bytes(raw)
    frm = _decode_header(msg.get("From"))
    name, addr = _addr(frm)
    plain, htmls, cids, files, cid_total = [], [], {}, [], 0
    for part in msg.walk():
        ct = part.get_content_type()
        if part.is_multipart(): continue
        if ct == "message/rfc822": continue
        cid = (part.get("Content-ID") or "").strip().strip("<>").lower()
        if full and cid and ct.startswith("image/"):
            data = _payload_bytes(part)
            if len(data) <= MAX_CID_BYTES and cid_total + len(data) <= MAX_CID_TOTAL:
                cid_total += len(data)
                cids[cid] = f"data:{ct};base64,{base64.b64encode(data).decode()}"
                if (part.get_content_disposition() or "") != "attachment": continue
        if _is_attachment(part):
            if full: files.append({"name": _decode_header(part.get_filename() or "attachment"), "type": ct, "size": len(_payload_bytes(part))})
            continue
        if ct == "text/plain": plain.append(_text_of(part))
        elif ct == "text/html": htmls.append(_text_of(part))
    html_raw = "\n".join(htmls)
    text = "\n\n".join(p.strip() for p in plain if p.strip()) or (html_to_text(html_raw) if html_raw else "")
    out = {"from": frm, "from_name": name, "from_email": addr, "to": _decode_header(msg.get("To")),
           "cc": _decode_header(msg.get("Cc")), "subject": re.sub(r"\s+", " ", _decode_header(msg.get("Subject"))).strip(),
           "date": msg.get("Date"), "message_id": (msg.get("Message-ID") or "").strip(),
           "references": (msg.get("References") or "").strip(), "reply_to": _decode_header(msg.get("Reply-To")),
           "text": text, "snippet": snippet_of(text), "has_attachments": any(_is_attachment(p) for p in msg.walk() if not p.is_multipart()),
           "headers": "\n".join(f"{k}: {v}" for k, v in msg.items() if k.lower() in ("list-unsubscribe", "list-id", "precedence"))}
    if full:
        clean, remote = sanitize_html(html_raw, cids) if html_raw else ("", False)
        out |= {"html": clean or None, "remote_content": remote, "attachments": files}
    return out
