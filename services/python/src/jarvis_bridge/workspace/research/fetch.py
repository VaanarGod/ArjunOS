# SPDX-License-Identifier: AGPL-3.0-only
# Replaces Odysseus src/search/content.py fetch_webpage_content for ArjunOS: same result shape
# ({success, title, content, og_image, error}) but every hop is checked by the ArjunOS network guard.
"""Fetch readable text from a public web page for deep research.

Safety: only http(s) to hosts whose every address is PUBLIC (no loopback, LAN or link-local, so a page or a
search result can never make the bridge reach Ollama, the bridge itself or the router); redirects are followed by
hand (max 4) and each hop is re-checked; offline mode refuses; body capped at 2 MB; only HTML/text is read;
no cookies or credentials are sent. The page text is untrusted data.
"""
from __future__ import annotations
import html as _html, re
from urllib.parse import urljoin, urlsplit
import httpx
from ...security.netguard import EndpointRejected, classify_ip, _resolve
from ...files.extract import html_to_text

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) ArjunOS-Research/0.1"
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 4
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_OG = re.compile(r"<meta[^>]+property=[\"']og:image[\"'][^>]+content=[\"']([^\"']+)", re.I)


def check_public_url(url: str, *, offline: bool, resolver=_resolve) -> str:
    try:
        p = urlsplit(url.strip())
    except ValueError as e:
        raise EndpointRejected(f"malformed URL: {e}") from e
    if p.scheme not in ("http", "https"): raise EndpointRejected("only http(s) pages can be read")
    if p.username or p.password: raise EndpointRejected("URLs with credentials are not read")
    if not p.hostname: raise EndpointRejected("URL has no host")
    if offline: raise EndpointRejected("offline mode is on: web research is disabled")
    classes = {classify_ip(ip) for ip in resolver(p.hostname)}
    if classes != {"public"}: raise EndpointRejected(f"{p.hostname} is not a public internet address")
    return url.strip()


async def fetch_webpage_content(url: str, *, offline: bool = False, timeout: float = 10.0, max_bytes: int = MAX_BYTES,
                                transport: httpx.AsyncBaseTransport | None = None, resolver=_resolve) -> dict:
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=timeout, transport=transport,
                                     headers={"User-Agent": UA, "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1"}) as c:
            cur = url
            for _ in range(MAX_REDIRECTS + 1):
                check_public_url(cur, offline=offline, resolver=resolver)
                async with c.stream("GET", cur) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                        cur = urljoin(cur, r.headers["location"]); continue
                    if r.status_code != 200: return {"success": False, "error": f"HTTP {r.status_code}"}
                    ctype = r.headers.get("content-type", "").lower()
                    if ctype and not any(t in ctype for t in ("html", "text/plain", "xml")):
                        return {"success": False, "error": f"not a readable page ({ctype.split(';')[0]})"}
                    buf = bytearray()
                    async for chunk in r.aiter_bytes():
                        buf += chunk
                        if len(buf) > max_bytes: break
                    raw = bytes(buf[:max_bytes]).decode(r.encoding or "utf-8", errors="replace")
                    break
            else:
                return {"success": False, "error": "too many redirects"}
    except EndpointRejected as e:
        return {"success": False, "error": str(e)}
    except httpx.HTTPError as e:
        return {"success": False, "error": f"{type(e).__name__}"}
    t = _TITLE.search(raw); og = _OG.search(raw)
    text = html_to_text(raw) if "<" in raw[:2000] else raw
    return {"success": bool(text.strip()), "url": cur, "title": _html.unescape(t.group(1).strip())[:300] if t else "",
            "content": text, "og_image": og.group(1) if og else "", "error": "" if text.strip() else "empty page"}
