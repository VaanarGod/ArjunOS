# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP routes: /v1/calendar/parse. Nothing is saved here; the app shows the event and saves it to Calendar.app."""
from __future__ import annotations
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from ...inference.base import ChatMessage, collect, task_opts
from ..cloud.presets import is_cloud_key
from .parse import parse_event


class ParseIn(BaseModel):
    text: str = Field(min_length=2, max_length=1000)
    model: str = Field(pattern=r"^[^|]{1,200}\|[^|]{1,300}$")
    timezone: str = Field(default="UTC", max_length=64)
    now: str | None = Field(default=None, max_length=40)


def router(ws) -> APIRouter:
    r = APIRouter()

    @r.post("/v1/calendar/parse")
    async def parse(p: ParseIn):
        key, _, model = p.model.partition("|")
        if is_cloud_key(key) and not ws.cloud.share_personal_context:
            raise HTTPException(409, "Your calendar is personal. Pick a local model, or allow sharing personal context with hosted models in Settings.")
        try: zone = ZoneInfo(p.timezone)
        except Exception: raise HTTPException(422, "Unknown time zone.")
        now = p.now or datetime.now(zone).strftime("%A %Y-%m-%d %H:%M")
        prov = ws.svc.provider_for(key)

        async def llm(messages, *, temperature=0.1, max_tokens=400, timeout=60):
            msgs = [ChatMessage(m["role"], m["content"]) for m in messages]
            text, _ = await asyncio.wait_for(collect(prov.chat_stream(model, msgs, **task_opts(max_tokens, temperature=temperature))), timeout)
            return text
        try: return await parse_event(p.text, llm, now=now, local_zone=p.timezone)
        except asyncio.TimeoutError: raise HTTPException(502, "The model didn't answer in time.")
        except (ValueError, TypeError) as e: raise HTTPException(422, str(e))

    return r
