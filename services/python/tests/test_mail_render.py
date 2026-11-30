# SPDX-License-Identifier: AGPL-3.0-only
"""Real-world MIME: encoded headers, multipart/alternative, quoted-printable and base64 bodies, cut-off previews,
servers that put UID after the literal, and an HTML sanitizer that keeps the look but drops anything active."""
import base64
from jarvis_bridge.workspace.cloud.secrets import MemorySecrets
from jarvis_bridge.workspace.mail import render
from jarvis_bridge.workspace.mail.mailbox import Mailbox, _messages

HTML = ('<html><head><title>x</title><style>.btn{color:red}</style><script>alert(1)</script></head>'
        '<body><div style="color:#333" onclick="evil()">Hello <b>Asha</b> &amp; team</div>'
        '<img src="cid:logo@x" onerror="evil()"><img src="https://track.example/p.gif">'
        '<a href="javascript:alert(1)">bad</a><a href="https://ok.example/">good</a>'
        '<iframe src="https://x"></iframe><form action="https://x"><input name=a>Field</form></body></html>')
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
B64_HTML = base64.encodebytes(HTML.encode()).decode()

GMAIL = (
    "From: =?UTF-8?B?QXNoYSBSw6Rv?= <asha@example.org>\r\nTo: me@example.com\r\n"
    "Subject: =?UTF-8?Q?Caf=C3=A9_plans_=E2=98=95?=\r\nMessage-ID: <m1@x>\r\nDate: Tue, 24 Nov 2026 10:00:00 +0000\r\n"
    "MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary=\"REL\"\r\n\r\n"
    "--REL\r\nContent-Type: multipart/alternative; boundary=\"ALT\"\r\n\r\n"
    "--ALT\r\nContent-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n"
    "Hello Asha & team, caf=C3=A9 at 5?=0D=0A\r\n\r\nOn Mon, Nov 23, 2026 Bob wrote:\r\n> old stuff\r\n"
    "--ALT\r\nContent-Type: text/html; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n\r\n" + B64_HTML +
    "--ALT--\r\n--REL\r\nContent-Type: image/png\r\nContent-ID: <logo@x>\r\nContent-Transfer-Encoding: base64\r\n\r\n" + PNG +
    "\r\n--REL\r\nContent-Type: application/pdf; name=\"inv.pdf\"\r\nContent-Disposition: attachment; filename=\"inv.pdf\"\r\n"
    "Content-Transfer-Encoding: base64\r\n\r\nJVBERi0=\r\n--REL--\r\n").encode()


def test_headers_body_and_snippet_are_decoded():
    p = render.parse(GMAIL)
    assert p["subject"] == "Café plans ☕" and p["from_name"] == "Asha Räo" and p["from_email"] == "asha@example.org"
    assert p["snippet"].startswith("Hello Asha & team, café at 5?") and "wrote" not in p["snippet"] and "--ALT" not in p["snippet"]
    assert "Content-Type" not in p["text"] and p["attachments"] == [{"name": "inv.pdf", "type": "application/pdf", "size": 5}]


def test_html_is_sanitized_but_keeps_its_look():
    h = render.parse(GMAIL)["html"]
    assert "<b>Asha</b>" in h and 'style="color:#333"' in h and ".btn{color:red}" in h and "&amp; team" in h
    for bad in ("<script", "alert(", "onclick", "onerror", "javascript:", "<iframe", "<form", "<input", "<title"):
        assert bad not in h, bad
    assert 'src="data:image/png;base64,' in h and 'href="https://ok.example/"' in h and "Field" in h
    assert render.parse(GMAIL)["remote_content"] is True


def test_cut_off_preview_still_reads_cleanly():
    html_only = ("From: Shop <s@shop.example>\r\nSubject: Sale\r\nContent-Type: text/html; charset=utf-8\r\n"
                 "Content-Transfer-Encoding: base64\r\n\r\n").encode() + base64.encodebytes(("<p>‌‌ Big sale today</p>" + "<p>x</p>" * 500).encode())
    p = render.parse(html_only[:400], full=False)
    assert p["snippet"].startswith("Big sale today") and "<p>" not in p["snippet"]


def test_uid_after_the_literal_and_unsolicited_updates():
    rows = [(b"1 (BODY[]<0> {5}", b"AAAAA"), b" UID 41 FLAGS (\\Seen))", b"9 (FLAGS (\\Seen) UID 99)",
            (b"2 (UID 42 FLAGS () BODY[]<0> {5}", b"BBBBB"), b")"]
    got = list(_messages(rows))
    assert [m[1] for m in got] == [b"AAAAA", b"BBBBB"] and b"UID 41" in got[0][0] and b"UID 99" not in got[0][0]


class OneMsgIMAP:
    def login(self, u, p): pass
    def select(self, f, readonly=False): return "OK", [b"1"]
    def uid(self, cmd, *a):
        if cmd == "SEARCH": return "OK", [b"7"]
        return "OK", [(b"1 (BODY[]<0> {%d}" % len(GMAIL), GMAIL), b" UID 7 FLAGS ())"]
    def logout(self): pass


def test_mailbox_list_and_read_use_the_parser(tmp_path):
    box = Mailbox(tmp_path, MemorySecrets(), imap_factory=lambda c: OneMsgIMAP(), resolver=lambda h: ["93.184.216.34"])
    box.save_account({"imap_host": "imap.example.com", "smtp_host": "smtp.example.com", "smtp_security": "ssl", "username": "me"}, "pw")
    [it] = box.list()
    assert it["uid"] == "7" and it["subject"] == "Café plans ☕" and it["unread"] and it["from_name"] == "Asha Räo"
    assert box.list(fresh=False) == [it]
    m = box.read("7")
    assert m["html"] and "<script" not in m["html"] and "café at 5" in m["body"]
