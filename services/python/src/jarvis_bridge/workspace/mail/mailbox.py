# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/email/email_helpers.py (_open_imap_connection, _send_smtp_message, _extract_text) and
# routes/email/email_routes.py (/list, /read, /draft, /send, /mark-read, /archive) for one IMAP/SMTP account.
"""One mail account over IMAP and SMTP. The password lives in the macOS Keychain; TLS is always on."""
from __future__ import annotations
import email, email.utils, html, imaplib, ipaddress, json, os, re, smtplib, socket, ssl, threading, time
from datetime import datetime, timezone
from email.mime.text import MIMEText
from pathlib import Path
from ...security.netguard import classify_ip, _resolve
from .odysseus import _decode_header, _detect_drafts_folder, _detect_sent_folder
from . import render

KEY = "mail-password"
MAX_LIST = 100
MAX_FETCH_BYTES = 3_000_000
PREVIEW_BYTES = 24_576          # headers + the start of the body: enough for a clean preview line
LIST_TTL = 60                   # seconds a fetched inbox list is reused (tab switches, triage right after a refresh)


SMTP_TIMEOUT = 45                     # seconds for each connect / TLS handshake / reply


class MailError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message); self.status = status


def check_host(host: str, *, offline: bool, resolver=_resolve):
    """Mail servers must be on the internet (or this Mac, for a local bridge such as Proton Mail Bridge); never the LAN."""
    if offline: raise MailError(409, "Offline mode is on, so email is turned off.")
    if not host or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host): raise MailError(422, "That isn't a valid server name.")
    try: classes = {classify_ip(ipaddress.ip_address(str(ip))) for ip in resolver(host)}
    except Exception: raise MailError(502, f"Couldn't find the server {host}.")
    if "blocked" in classes or "lan" in classes: raise MailError(422, f"{host} is on your local network or a blocked range; only internet mail servers are allowed.")


def _decode_part(part) -> str:
    payload = part.get_payload(decode=True)
    if payload is None: return ""
    for cs in (part.get_content_charset(), "utf-8", "latin-1"):
        try: return payload.decode(cs or "utf-8")
        except (LookupError, UnicodeDecodeError): continue
    return payload.decode("utf-8", errors="replace")


def extract_text(msg) -> str:
    """Odysseus _extract_text: plain parts first, else the first HTML part with tags removed. Kept for callers that pass a
    parsed message; the mail views use render.parse."""
    def strip_html(t: str) -> str:
        t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", t)
        t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I); t = re.sub(r"</(?:p|div|li|tr|h[1-6])\s*>", "\n", t, flags=re.I)
        t = html.unescape(re.sub(r"<[^>]+>", "", t)); t = re.sub(r"[ \t]+\n", "\n", t)
        return re.sub(r"\n{3,}", "\n\n", t).strip()
    if msg.is_multipart():
        plain, htmls = [], []
        for part in msg.walk():
            ct, cd = part.get_content_type(), part.get_content_disposition()
            if cd == "attachment": continue
            if ct == "text/plain": plain.append(_decode_part(part))
            elif ct == "text/html" and not htmls: htmls.append(strip_html(_decode_part(part)))
        return "\n".join(t for t in (plain or htmls) if t).strip()
    text = _decode_part(msg)
    return strip_html(text) if msg.get_content_type() == "text/html" else text.strip()


def attachments(msg) -> list[dict]:
    out = []
    for part in msg.walk():
        if part.get_content_disposition() == "attachment" or (part.get_filename() and not part.get_content_type().startswith("text/")):
            out.append({"name": _decode_header(part.get_filename() or "attachment"), "type": part.get_content_type(),
                        "size": len(part.get_payload(decode=True) or b"")})
    return out


class Mailbox:
    def __init__(self, state_dir: Path, secrets, *, offline: bool = False, imap_factory=None, smtp_factory=None, resolver=_resolve):
        self.path = Path(state_dir) / "mail.json"; self.secrets = secrets; self.offline = offline
        self._imap_factory, self._smtp_factory, self._resolver = imap_factory, smtp_factory, resolver
        self.config = json.loads(self.path.read_text()) if self.path.exists() else {}
        self._lists: dict[tuple, tuple[float, list]] = {}; self._lock = threading.Lock()

    # ---- account ----
    @property
    def configured(self) -> bool: return bool(self.config.get("imap_host") and self.secrets.get(KEY))

    def public_config(self) -> dict:
        return {k: self.config.get(k) for k in ("imap_host", "imap_port", "smtp_host", "smtp_port", "smtp_security", "username", "from_address", "display_name")} \
            | {"configured": self.configured, "offline": self.offline}

    def save_account(self, cfg: dict, password: str | None):
        for h in (cfg.get("imap_host"), cfg.get("smtp_host")): check_host(h or "", offline=self.offline, resolver=self._resolver)
        if cfg.get("smtp_security") not in ("ssl", "starttls"): raise MailError(422, "SMTP security must be ssl or starttls.")
        self.config = {k: cfg.get(k) for k in ("imap_host", "imap_port", "smtp_host", "smtp_port", "smtp_security", "username", "from_address", "display_name")}
        tmp = self.path.with_suffix(".tmp"); tmp.write_text(json.dumps(self.config)); os.chmod(tmp, 0o600); os.replace(tmp, self.path)
        if password: self.secrets.set(KEY, password)

    def forget(self):
        self.secrets.delete(KEY); self.config = {}
        if self.path.exists(): self.path.unlink()

    # ---- connections ----
    def _imap(self):
        if not self.configured: raise MailError(409, "Set up your mail account first.")
        c = self.config; check_host(c["imap_host"], offline=self.offline, resolver=self._resolver)
        try:
            if self._imap_factory: conn = self._imap_factory(c)
            else:
                port = int(c.get("imap_port") or 993)
                ctx = ssl.create_default_context()
                if port == 993: conn = imaplib.IMAP4_SSL(c["imap_host"], port, ssl_context=ctx, timeout=30)
                else: conn = imaplib.IMAP4(c["imap_host"], port, timeout=30); conn.starttls(ssl_context=ctx)   # never plain text
                imaplib._MAXLINE = 50_000_000
            conn.login(c["username"], self.secrets.get(KEY))
            return conn
        except imaplib.IMAP4.error as e: raise MailError(401, f"The mail server refused the login: {e}")
        except (OSError, ssl.SSLError, socket.timeout) as e: raise MailError(502, f"Couldn't connect to {c['imap_host']}: {e}")

    @staticmethod
    def _close(conn):
        try: conn.logout()
        except Exception: pass

    def test(self) -> dict:
        conn = self._imap()
        try:
            st, data = conn.select("INBOX", readonly=True)
            return {"ok": st == "OK", "messages": int(data[0]) if st == "OK" and data and data[0] else 0}
        finally: self._close(conn)

    # ---- reading ----
    def list(self, limit: int = 40, folder: str = "INBOX", *, fresh: bool = True) -> list[dict]:
        """Newest first. With fresh=False a list fetched in the last LIST_TTL seconds is reused instead of a new IMAP round trip."""
        key = (folder, max(1, min(limit, MAX_LIST)))
        if not fresh:
            with self._lock: hit = self._lists.get(key)
            if hit and time.monotonic() - hit[0] < LIST_TTL: return [dict(i) for i in hit[1]]
        conn = self._imap()
        try:
            st, _ = conn.select(_quote(folder), readonly=True)
            if st != "OK": raise MailError(404, f"No folder {folder}.")
            st, data = conn.uid("SEARCH", None, "ALL")
            uids = (data[0] or b"").split()[-key[1]:]
            if not uids: return []
            st, rows = conn.uid("FETCH", b",".join(uids).decode(), f"(UID FLAGS RFC822.SIZE BODY.PEEK[]<0.{PREVIEW_BYTES}>)")
            out = []
            for meta, raw in _messages(rows):
                m = re.search(rb"UID (\d+)", meta); flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
                if not m: continue
                fl = flags.group(1) if flags else b""
                try: p = render.parse(raw, full=False)
                except Exception: continue
                out.append({"uid": m.group(1).decode(), "from": p["from"], "from_name": p["from_name"], "from_email": p["from_email"],
                            "to": p["to"], "subject": p["subject"] or "(no subject)", "date": _iso(p["date"]),
                            "message_id": p["message_id"], "unread": b"\\Seen" not in fl, "flagged": b"\\Flagged" in fl,
                            "snippet": p["snippet"], "has_attachments": p["has_attachments"], "headers": p["headers"]})
            out.sort(key=lambda i: int(i["uid"]), reverse=True)
            with self._lock: self._lists[key] = (time.monotonic(), [dict(i) for i in out])
            return out
        finally: self._close(conn)

    def read(self, uid: str, folder: str = "INBOX") -> dict:
        if not re.fullmatch(r"\d{1,12}", uid or ""): raise MailError(404, "No such message.")
        conn = self._imap()
        try:
            conn.select(_quote(folder), readonly=True)
            st, rows = conn.uid("FETCH", uid, "(UID FLAGS BODY.PEEK[])")
            msgs = list(_messages(rows))
            if st != "OK" or not msgs: raise MailError(404, "No such message.")
            p = render.parse(msgs[0][1][:MAX_FETCH_BYTES], full=True)
            return {"uid": uid, "from": p["from"], "from_name": p["from_name"], "from_email": p["from_email"], "to": p["to"], "cc": p["cc"],
                    "subject": p["subject"] or "(no subject)", "date": _iso(p["date"]), "message_id": p["message_id"],
                    "references": p["references"], "reply_to": p["reply_to"], "body": p["text"][:200_000],
                    "html": p["html"], "remote_content": p["remote_content"], "attachments": p["attachments"]}
        finally: self._close(conn)

    def set_flag(self, uid: str, flag: str, on: bool, folder: str = "INBOX"):
        if flag not in ("\\Seen", "\\Flagged") or not re.fullmatch(r"\d{1,12}", uid or ""): raise MailError(422, "bad flag")
        conn = self._imap()
        try: conn.select(_quote(folder)); conn.uid("STORE", uid, "+FLAGS" if on else "-FLAGS", f"({flag})")
        finally: self._close(conn)
        with self._lock:                                              # keep the cached list in step with the server
            for _, items in self._lists.values():
                for i in items:
                    if i["uid"] == uid:
                        if flag == "\\Seen": i["unread"] = not on
                        else: i["flagged"] = on

    # ---- writing ----
    def _compose(self, to: str, subject: str, body: str, *, cc: str = "", in_reply_to: str = "", references: str = "") -> MIMEText:
        c = self.config
        msg = MIMEText(body, "plain", "utf-8")
        msg["From"] = email.utils.formataddr((c.get("display_name") or "", c.get("from_address") or c.get("username")))
        msg["To"] = to
        if cc: msg["Cc"] = cc
        msg["Subject"] = subject; msg["Date"] = email.utils.formatdate(localtime=True); msg["Message-ID"] = email.utils.make_msgid()
        if in_reply_to: msg["In-Reply-To"] = in_reply_to; msg["References"] = (references + " " + in_reply_to).strip()
        return msg

    def save_draft(self, **kw) -> dict:
        msg = self._compose(**kw)
        conn = self._imap()
        try:
            folder = _detect_drafts_folder(conn)
            st, data = conn.append(_quote(folder), "\\Draft", None, msg.as_bytes())
            if st != "OK": raise MailError(502, f"The server didn't save the draft ({st}).")
            return {"saved": True, "folder": folder}
        finally: self._close(conn)

    def _smtp_open(self, c: dict):
        """Connect and secure the SMTP connection. A connection or TLS handshake that fails or stalls is tried once more the other
        standard way (SSL on 465 <-> STARTTLS on 587): a network that blocks or stalls one port often lets the other through.
        Raises MailError 503 (nothing was sent)."""
        if self._smtp_factory: return self._smtp_factory(c)
        def ssl_mode(port): return smtplib.SMTP_SSL(c["smtp_host"], port, context=ssl.create_default_context(), timeout=SMTP_TIMEOUT)
        def tls_mode(port):
            s = smtplib.SMTP(c["smtp_host"], port, timeout=SMTP_TIMEOUT)
            try: s.starttls(context=ssl.create_default_context()); return s
            except Exception: s.close(); raise
        first = (ssl_mode, int(c.get("smtp_port") or 465)) if c.get("smtp_security") == "ssl" else (tls_mode, int(c.get("smtp_port") or 587))
        other = (tls_mode, 587) if first[0] is ssl_mode else (ssl_mode, 465)
        err = None
        for how, port in (first, other):
            try: return how(port)
            except (smtplib.SMTPException, OSError, ssl.SSLError) as e: err = e
        raise MailError(503, f"Couldn't reach the mail server {c['smtp_host']}: {err}")

    def send(self, **kw) -> dict:
        """Only reached after the user pressed Send and confirmed in the app."""
        msg = self._compose(**kw); c = self.config
        recipients = [a for _, a in email.utils.getaddresses([kw.get("to", ""), kw.get("cc", "")]) if a]
        if not recipients: raise MailError(422, "Add at least one recipient.")
        check_host(c["smtp_host"], offline=self.offline, resolver=self._resolver)
        s = self._smtp_open(c)                                            # nothing has been sent if this fails: safe to try again
        try:
            s.login(c["username"], self.secrets.get(KEY)); s.sendmail(msg["From"], recipients, msg.as_bytes()); s.quit()
        except smtplib.SMTPAuthenticationError as e: raise MailError(401, f"The mail server refused the login: {e.smtp_error!r}")
        except (smtplib.SMTPException, OSError, ssl.SSLError) as e: raise MailError(502, f"Sending failed: {e}")
        try:                                                              # keep a copy in Sent, like Odysseus
            conn = self._imap()
            try: conn.append(_quote(_detect_sent_folder(conn)), "\\Seen", None, msg.as_bytes())
            finally: self._close(conn)
        except MailError: pass
        return {"sent": True, "recipients": recipients}


def _quote(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _pairs(rows):
    for r in rows or []:
        if isinstance(r, tuple) and len(r) >= 2: yield r[0], r[1] if isinstance(r[1], bytes) else b""


def _messages(rows):
    """One (metadata, literal) pair per message in a FETCH answer. Servers may put UID and FLAGS before or after the
    literal (imaplib hands the part after it over as a separate bytes item), so both are joined into the metadata.
    Unsolicited updates for other messages (b'3 (FLAGS ...)') start a new response and are ignored."""
    cur = None
    for r in rows or []:
        if isinstance(r, tuple) and len(r) >= 2:
            if cur: yield cur[0], cur[1]
            cur = [r[0] or b"", r[1] if isinstance(r[1], bytes) else b""]
        elif isinstance(r, bytes) and cur is not None and not re.match(rb"^\d+ \(", r):
            cur[0] += r
    if cur: yield cur[0], cur[1]


def _snippet(raw: bytes) -> str:
    try:
        msg = email.message_from_bytes(raw)
        t = extract_text(msg) if msg.get_content_type().startswith(("text/", "multipart/")) else ""
    except Exception: t = ""
    return re.sub(r"\s+", " ", t)[:300]


def _iso(date: str | None) -> str:
    try: return email.utils.parsedate_to_datetime(date).astimezone(timezone.utc).isoformat() if date else ""
    except (TypeError, ValueError): return ""
