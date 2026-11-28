# SPDX-License-Identifier: AGPL-3.0-only
# Copied from Odysseus routes/email/email_helpers.py (_decode_header, _detect_sent_folder, _detect_drafts_folder,
# _extract_reply, _build_email_summary_messages, _apply_email_style_mechanics, _EMAIL_REPLY_SYS_PROMPT_BASE) and
# src/builtin_actions.py (_heuristic_email_urgency_verdict and the LLM triage prompt with its guards).
"""Odysseus's mail helpers and prompts."""
from __future__ import annotations
import email
import email.header
import re
import time
from ..textutil import strip_think

EMAIL_URGENCY_CATEGORY_TAGS = {
    "bills", "receipt", "travel", "calendar", "action-needed",
}


def _decode_header(raw):
    if not raw:
        return ""
    try:
        # make_header concatenates per RFC 2047: no spurious space between an
        # encoded-word and adjacent plain text (plain runs keep their own
        # whitespace), and the whitespace between two adjacent encoded-words is
        # dropped. The old " ".join produced "Re:  Jose"-style double spaces on
        # every non-ASCII subject or sender.
        return str(email.header.make_header(email.header.decode_header(raw)))
    except Exception:
        # Malformed header or unknown/invalid MIME charset (e.g. a spam header
        # like =?x-unknown-charset?B?...?=) makes make_header raise LookupError;
        # fall back to a lossy per-part decode. errors="replace" only covers
        # byte-decode errors, not codec lookup, hence the explicit utf-8 retry.
        decoded = []
        for data, charset in email.header.decode_header(raw):
            if isinstance(data, bytes):
                try:
                    decoded.append(data.decode(charset or "utf-8", errors="replace"))
                except (LookupError, ValueError):
                    decoded.append(data.decode("utf-8", errors="replace"))
            else:
                decoded.append(data)
        return "".join(decoded)


def _detect_sent_folder(conn):
    """Find the server's Sent folder name. Returns 'Sent' if nothing matches.

    Different IMAP servers expose the sent folder under different names:
      Dovecot/typical: "Sent"
      Gmail:          "[Gmail]/Sent Mail"
      Outlook/EWS:    "Sent Items"
      Some hosts:     "INBOX.Sent"
    """
    candidates = ("Sent", "[Gmail]/Sent Mail", "Sent Mail", "Sent Items", "INBOX.Sent")
    try:
        status, folders = conn.list()
        if status != "OK" or not folders:
            return "Sent"
        names = []
        for f in folders:
            decoded = f.decode() if isinstance(f, bytes) else str(f)
            m = re.search(r'"([^"]*)"\s*$|(\S+)\s*$', decoded)
            if m:
                names.append(m.group(1) or m.group(2))
        # Prefer \Sent flag in LIST response if present.
        for f in folders:
            decoded = f.decode() if isinstance(f, bytes) else str(f)
            if r"\Sent" in decoded:
                m = re.search(r'"([^"]*)"\s*$|(\S+)\s*$', decoded)
                if m:
                    return m.group(1) or m.group(2)
        for c in candidates:
            if c in names:
                return c
    except Exception:
        pass
    return "Sent"


def _detect_drafts_folder(conn):
    """Find the server's Drafts folder name. Gmail usually exposes
    "[Gmail]/Drafts"; other servers often use "Drafts"."""
    candidates = ("Drafts", "[Gmail]/Drafts", "Draft", "INBOX.Drafts")
    try:
        status, folders = conn.list()
        if status != "OK" or not folders:
            return "Drafts"
        names = []
        for f in folders:
            decoded = f.decode() if isinstance(f, bytes) else str(f)
            m = re.search(r'"([^"]*)"\s*$|(\S+)\s*$', decoded)
            if m:
                names.append(m.group(1) or m.group(2))
        for f in folders:
            decoded = f.decode() if isinstance(f, bytes) else str(f)
            if r"\Drafts" in decoded or r"\Draft" in decoded:
                m = re.search(r'"([^"]*)"\s*$|(\S+)\s*$', decoded)
                if m:
                    return m.group(1) or m.group(2)
        for c in candidates:
            if c in names:
                return c
    except Exception:
        pass
    return "Drafts"


_REPLY_OPEN_RE = re.compile(r"<<<\s*(?:REPLY|SUMMARY|OUTPUT)\s*>>+", re.I)
_REPLY_CLOSE_RE = re.compile(r"<<<\s*END\s*>>+", re.I)
_REPLY_ROLE_MARKER_RE = re.compile(r"</?\|(?:assistant|assistan|user|system|tool)\|>?|</\|end\|>?", re.I)
_SUMMARY_BULLET_RE = re.compile(r"^(?:[-*\u2022]\s+|\d+[.)]\s+)")


def _extract_reply(text: str) -> str:
    """Pull the final email reply out of a model response.

    Positive extraction beats blocklist stripping: the model is asked to fence
    its reply in <<<REPLY>>> ... <<<END>>> markers, so we keep ONLY that region
    and ignore whatever reasoning came before/after it. Deterministic, and it
    can never clip a legit reply that merely opens reflectively.

    Fallbacks when the markers are absent (older/weaker models): we just run the
    usual think-strip on the whole text — strictly no worse than before. A
    second think-strip pass always runs on the extracted body too, in case the
    model also reasoned *inside* the markers.
    """
    if not text:
        return ""
    t = text
    m = _REPLY_OPEN_RE.search(t)
    if m:
        rest = t[m.end():]
        c = _REPLY_CLOSE_RE.search(rest)
        t = rest[:c.start()] if c else rest
    # Drop any stray/duplicate marker tokens, then strip think markup.
    t = _REPLY_OPEN_RE.sub("", t)
    t = _REPLY_CLOSE_RE.sub("", t)
    t = _REPLY_ROLE_MARKER_RE.sub("", t)
    return strip_think(t).strip()


def _build_email_summary_messages(sender: str, subject: str, body_for_llm: str) -> list[dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "You are an email summarizer. Format: 1-3 short bullet points "
                "(use '- '). Cover: main point, action items, deadlines. If the "
                "email has attachments (marked '--- ATTACHMENTS ---'), USE THEIR "
                "CONTENTS - pull invoice totals, deadlines, key clauses, concrete "
                "numbers/dates from PDFs/docs into the bullets. Be terse.\n\n"
                "OUTPUT FORMAT: Put ONLY the bullet points between these exact "
                "markers, each on its own line:\n"
                "<<<SUMMARY>>>\n"
                "- ...\n"
                "<<<END>>>\n"
                "Any reasoning must come BEFORE <<<SUMMARY>>> (ideally inside "
                "<think>...</think>). Only the text between the markers is kept."
            ),
        },
        {
            "role": "user",
            "content": (
                f"From: {sender}\nSubject: {subject}\n\n{body_for_llm[:12000]}"
                "\n\n---\n\nSummarize the email. Output the bullets between "
                "<<<SUMMARY>>> and <<<END>>>."
            ),
        },
    ]


def _apply_email_style_mechanics(text: str) -> str:
    """Enforce deterministic writing-style mechanics that models often miss."""
    if not text:
        return ""
    return (
        text.replace("—", "--")
        .replace("–", "--")
        .replace("’", "'")
        .replace("‘", "'")
    )


_EMAIL_REPLY_SYS_PROMPT_BASE = (
    "You are drafting an email reply. Write only the reply body, no subject line, "
    "and no extra commentary. The saved WRITING STYLE below outranks generic tone guidance. "
    "If the saved style says to use a greeting/sign-off, include them. For English replies, "
    "default to 'Hi [Name]' rather than 'Hey'. Be direct and concise. Match the tone of the "
    "original email without violating the saved style.\n\n"
    "MECHANICAL STYLE RULES — CRITICAL: Never use an em dash or en dash; use -- instead. "
    "Never use curly apostrophes; write I'm, don't, we'll with straight '. Do not start "
    "with 'Hey' unless the saved style explicitly requests it.\n\n"
    "IDENTITY RULE — CRITICAL: write as the user/mailbox owner only. NEVER sign as, "
    "speak as, or imply you are the recipient, original sender, quoted sender, spouse, "
    "assistant, company, or any third party. Do not copy a name from the quoted thread "
    "into the sign-off. If a writing style below names a signature, use only that "
    "signature; otherwise omit the sign-off.\n\n"
    "CRITICAL RULE: NEVER invent facts, names, dates, phone numbers, emails, addresses, "
    "or any specifics not explicitly present in the RELEVANT CONTEXT section below or "
    "the original email itself. If the sender asks for information you don't have in "
    "the context, say plainly that you don't have it on hand — do NOT guess or fabricate. "
    "Do not promise to 'look it up' or 'get back to you soon' as a way to pad the reply. "
    "If you have no real information to offer, write a short honest reply (2-4 sentences max).\n\n"
    "OUTPUT FORMAT — IMPORTANT: Put ONLY the final email reply between these exact markers, "
    "each on its own line:\n"
    "<<<REPLY>>>\n"
    "(the reply body goes here)\n"
    "<<<END>>>\n"
    "Start with <<<REPLY>>> immediately. Do not output reasoning, planning, or notes-to-self. "
    "Only the final reply belongs between <<<REPLY>>> and <<<END>>>."
)


def _heuristic_email_urgency_verdict(
    item: dict,
    *,
    triage_version: int,
    category_tags=None,
) -> dict:
    """Conservative non-LLM email triage.

    This runs in the scheduled email-tag task and must not turn ordinary
    transactional/company receipts into urgent mail. Receipts, invoices, and
    payments are category signals first; they become response/urgency signals
    only when paired with real action language or consequence/deadline language.
    """
    category_tags = set(category_tags or EMAIL_URGENCY_CATEGORY_TAGS)
    blob = (
        f"{item.get('headers','')}\n{item.get('from','')}\n"
        f"{item.get('subject','')}\n{item.get('body','')}"
    ).lower()
    response_tags = []
    type_candidates = []

    def add_response(tag: str):
        if tag in category_tags and tag not in response_tags:
            response_tags.append(tag)

    def add_type(tag: str):
        if tag in category_tags and tag not in type_candidates:
            type_candidates.append(tag)

    bulkish = bool(re.search(
        r"\b(list-unsubscribe|list-id|mailchimp|mailchimpapp|view this email in your browser|unsubscribe|newsletter|digest|precedence:\s*bulk)\b",
        blob,
    ))
    marketingish = bool(re.search(
        r"\b(advertisement|sponsored|promo|promotion|sale|discount|offer|limited time|deal|coupon|shop now|buy now|membership|rewards?)\b",
        blob,
    ))
    receiptish = bool(re.search(
        r"\b(receipt|order|注文|payment confirmation|delivery|shipment|tracking|お届け|購入)\b",
        blob,
    ))
    billish = bool(re.search(
        r"\b(bill|billing|amount due|overdue|pay by|payment due|subscription could not be renewed)\b",
        blob,
    ))
    legalish = bool(re.search(
        r"\b(court|charge|legal|lawyer|solicitor|claim|judgment|registration fee|debt)\b",
        blob,
    ))

    if bulkish or marketingish:
        add_type("newsletter")
    if receiptish:
        add_type("receipt")
    if billish:
        add_type("bills")
    if legalish:
        add_type("legal")
    if re.search(r"\b(flight|hotel|booking|reservation|itinerary|train|ticket|trip|旅|予約)\b", blob):
        add_type("travel")
    if re.search(r"\b(ticket|case|support|helpdesk|request)\b", blob):
        add_type("support")
    if re.search(r"\b(meeting|appointment|calendar|invite|event|schedule|予定|保育園|連絡帳)\b", blob):
        add_response("calendar")

    explicit_action = bool(re.search(
        r"\b(action required|required action|please reply|please respond|deadline|by \d{1,2} |"
        r"submit|sign|confirm|approval|waiting outside|locked out|can't get in|cannot get in)\b",
        blob,
    ))
    consequence_action = bool(re.search(
        r"\b(pay within|pay by|payment due|amount due|overdue|final notice|past due|"
        r"subscription could not be renewed|debt|court|legal|lawyer|solicitor|claim|judgment)\b",
        blob,
    ))
    if explicit_action or consequence_action:
        add_response("action-needed")

    type_priority = ("bills", "receipt", "travel")
    tags = [*response_tags]
    for type_tag in type_priority:
        if type_tag in type_candidates and type_tag not in tags:
            tags.append(type_tag)
        if len(tags) >= len(response_tags) + 2:
            break

    score = 0
    reason = "categorized by email metadata"
    if "action-needed" in response_tags:
        score = 2
        reason = "action likely needed"
    if re.search(r"\b(urgent|immediately|final notice|locked out|waiting outside|can't get in|cannot get in)\b", blob):
        score = 3
        reason = "urgent wording"
    if (bulkish or marketingish) and score < 2:
        score = 0
        reason = "bulk marketing/newsletter"

    _from_raw = item.get("from", "") or ""
    if "<" in _from_raw:
        _from_short = _from_raw.split("<", 1)[0].strip().strip('"') or _from_raw
    else:
        _from_short = _from_raw
    return {
        "score": max(0, min(3, score)),
        "tags": tags[:4],
        "spam": False,
        "reason": reason,
        "subject": (item.get("subject") or "")[:200],
        "from": _from_short[:120],
        "triage_version": triage_version,
        "message_id": (item.get("message_id") or "").strip(),
        "unread": bool(item.get("unread")),
        "ts": time.time(),
    }
