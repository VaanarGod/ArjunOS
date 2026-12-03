# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/email/email_routes.py (account setup, /list, /read, /mark-read, /flag, /summarize,
# /ai-reply, /draft, /send) for one account.
"""HTTP routes: /v1/mail. Sending happens only on an explicit user action with confirm=true."""
from __future__ import annotations
import asyncio
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from ...inference.base import ChatMessage, ProviderError, collect, task_opts
from ..cloud.presets import is_cloud_key
from .mailbox import MailError

BUSY_STATUS = (429, 502, 503, 504)
BUSY_RETRIES = (2.0, 6.0)                                 # seconds before the 2nd and 3rd try


def _provider_text(e: ProviderError) -> str:
    """What a failed model call means, in words, instead of a bare 500."""
    if e.status in (503, 529): return "The model's server is busy right now (HTTP 503). It was tried 3 times; try again in a minute or pick another model."
    if e.status == 429: return "The model's server says too many requests (HTTP 429). Wait a minute, or pick another model."
    if e.status in (401, 403): return "The model's server refused the key (HTTP %d). Check it in Settings → Cloud models." % e.status
    if e.status == 404: return "The model's server doesn't know this model (HTTP 404). Pick another model."
    return f"The model failed: {e}"

REF = r"^[^|]{1,200}\|[^|]{1,300}$"
HOST = r"^[A-Za-z0-9.-]{1,253}$"


class AccountIn(BaseModel):
    imap_host: str = Field(pattern=HOST)
    imap_port: int = Field(default=993, ge=1, le=65535)
    smtp_host: str = Field(pattern=HOST)
    smtp_port: int = Field(default=465, ge=1, le=65535)
    smtp_security: Literal["ssl", "starttls"] = "ssl"
    username: str = Field(min_length=1, max_length=320)
    from_address: str = Field(default="", max_length=320)
    display_name: str = Field(default="", max_length=200)
    password: Optional[str] = Field(default=None, max_length=1000)     # kept only in the Keychain


class ModelIn(BaseModel):
    model: str = Field(pattern=REF)


class TriageIn(BaseModel):
    model: Optional[str] = Field(default=None, pattern=REF)
    limit: int = Field(default=40, ge=1, le=100)
    rules: str = Field(default="", max_length=2000)


class ReplyIn(ModelIn):
    hint: str = Field(default="", max_length=2000)
    style: str = Field(default="", max_length=3000)


class FlagIn(BaseModel):
    flag: Literal["seen", "flagged"]
    on: bool = True


class ComposeIn(BaseModel):
    to: str = Field(min_length=3, max_length=2000)
    cc: str = Field(default="", max_length=2000)
    subject: str = Field(default="", max_length=998)
    body: str = Field(default="", max_length=200_000)
    in_reply_to: str = Field(default="", max_length=998)
    references: str = Field(default="", max_length=8000)


class SendIn(ComposeIn):
    confirm: bool = False


def router(ws) -> APIRouter:
    r = APIRouter()
    box, ai = ws.mail, ws.mail_ai

    async def run(fn, *a, **k):
        try: return await asyncio.to_thread(fn, *a, **k)
        except MailError as e: raise HTTPException(e.status, str(e))

    def llm_for(ref: str):
        key, _, model = ref.partition("|")
        if is_cloud_key(key) and not ws.cloud.share_personal_context:
            raise HTTPException(409, "Email is personal. Turn on sharing personal context with hosted models in Settings, or pick a local model.")
        prov = ws.svc.provider_for(key)

        async def call(messages, *, temperature=0.3, max_tokens=1024, timeout=150):
            msgs = [ChatMessage(m["role"], str(m.get("content") or "")) for m in messages]
            for wait in (*BUSY_RETRIES, None):                # a busy hosted model (HTTP 429/503) is asked again a few seconds later
                try:
                    text, last = await asyncio.wait_for(collect(prov.chat_stream(model, msgs, **task_opts(max_tokens, temperature=temperature))), timeout)
                except ProviderError as e:
                    if wait is None or e.status not in BUSY_STATUS: raise
                    await asyncio.sleep(wait); continue
                err = getattr(last, "error", None)
                if err and not text:
                    if wait is not None and getattr(err, "status", None) in BUSY_STATUS: await asyncio.sleep(wait); continue
                    raise RuntimeError(str(getattr(err, "message", None) or err))
                return text
        return call

    async def model_call(coro):
        try: return await coro
        except HTTPException: raise
        except ProviderError as e: raise HTTPException(502, _provider_text(e)) from None
        except (asyncio.TimeoutError, RuntimeError) as e: raise HTTPException(502, f"The model didn't answer: {e}" if str(e) else "The model didn't answer in time. It may still be loading: try again in a moment, or pick a smaller model.")

    @r.get("/v1/mail/account")
    async def account(): return box.public_config()

    @r.put("/v1/mail/account")
    async def save(a: AccountIn):
        cfg = a.model_dump(exclude={"password"})
        if not a.password and not box.secrets.get("mail-password"): raise HTTPException(422, "Enter the account password (or an app password).")
        await run(box.save_account, cfg, a.password)
        ai.forget()
        return box.public_config()

    @r.delete("/v1/mail/account")
    async def forget():
        box.forget(); ai.forget(); return {"ok": True}

    @r.post("/v1/mail/account/test")
    async def test(): return await run(box.test)

    @r.get("/v1/mail/messages")
    async def messages(limit: int = 40, folder: str = "INBOX", fresh: bool = True):
        items = await run(box.list, max(1, min(limit, 100)), folder[:200], fresh=fresh)
        tri = ai.cached(items)
        for it in items: it.pop("headers", None); it["triage"] = tri.get(it["uid"])
        return {"messages": items}

    @r.get("/v1/mail/messages/{uid}")
    async def read(uid: str, folder: str = "INBOX"): return await run(box.read, uid, folder[:200])

    @r.post("/v1/mail/messages/{uid}/flag")
    async def flag(uid: str, f: FlagIn, folder: str = "INBOX"):
        await run(box.set_flag, uid, "\\Seen" if f.flag == "seen" else "\\Flagged", f.on, folder[:200]); return {"ok": True}

    @r.post("/v1/mail/triage")
    async def triage(t: TriageIn):
        llm = llm_for(t.model) if t.model else None
        items = await run(box.list, t.limit, fresh=False)
        return await model_call(ai.triage(items, llm, rules=t.rules, limit=t.limit))

    @r.post("/v1/mail/messages/{uid}/summary")
    async def summary(uid: str, m: ModelIn, folder: str = "INBOX"):
        llm = llm_for(m.model); msg = await run(box.read, uid, folder[:200])
        return {"summary": await model_call(ai.summarize(msg, llm))}

    @r.post("/v1/mail/messages/{uid}/reply")
    async def reply(uid: str, m: ReplyIn, folder: str = "INBOX"):
        llm = llm_for(m.model); msg = await run(box.read, uid, folder[:200])
        c = box.config
        text = await model_call(ai.reply(msg, llm, mailbox=c.get("from_address") or c.get("username") or "", hint=m.hint, style=m.style))
        subj = msg.get("subject") or ""
        return {"body": text, "to": msg.get("reply_to") or msg.get("from", ""),
                "subject": subj if subj.lower().startswith("re:") else f"Re: {subj}",
                "in_reply_to": msg.get("message_id", ""), "references": msg.get("references", "")}

    @r.post("/v1/mail/drafts")
    async def draft(c: ComposeIn): return await run(box.save_draft, **c.model_dump())

    @r.post("/v1/mail/send")
    async def send(s: SendIn):
        if not s.confirm: raise HTTPException(428, "Sending needs your confirmation in the app.")
        out = await run(box.send, **s.model_dump(exclude={"confirm"}))
        audit = getattr(ws.svc, "audit", None)
        if audit:
            try: audit.record(actor="user", decision="allowed", tool_id="mail.send", outcome="sent", detail={"recipients": len(out.get("recipients", []))})
            except Exception: pass
        return out

    return r
