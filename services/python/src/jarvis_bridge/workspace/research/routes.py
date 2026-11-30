# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/research/research_routes.py (start, status polling, cancel, result, library, delete).
"""HTTP routes: /v1/research."""
from __future__ import annotations
import asyncio
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from ...inference.base import ChatMessage, collect, task_opts
from .service import ResearchJobs

REF = r"^[^|]{1,200}\|[^|]{1,300}$"


class StartIn(BaseModel):
    query: str = Field(min_length=3, max_length=4000)
    model: str = Field(pattern=REF)
    max_rounds: int = Field(default=0, ge=0, le=20)          # 0 = Auto (the model decides, capped at 20)
    max_time: int = Field(default=300, ge=60, le=1800)
    category: Optional[Literal["product", "comparison", "howto", "factcheck"]] = None
    continue_from: Optional[str] = Field(default=None, max_length=32)


def router(ws) -> APIRouter:
    r = APIRouter()
    jobs: ResearchJobs = ws.research

    def llm_for(ref: str):
        key, _, model = ref.partition("|")
        prov = ws.svc.provider_for(key)             # local endpoints and "cloud:<id>" keys; offline blocks cloud

        async def call(messages, *, temperature=0.3, max_tokens=4096, timeout=60):
            msgs = [ChatMessage(m["role"], str(m.get("content") or "")) for m in messages]
            text, last = await asyncio.wait_for(collect(prov.chat_stream(model, msgs, **task_opts(max_tokens, temperature=temperature))), timeout)
            if getattr(last, "error", None) and not text: raise RuntimeError(str(last.error))
            return text
        return call

    @r.post("/v1/research")
    async def start(q: StartIn):
        if ws.offline: raise HTTPException(409, "Offline mode is on: deep research needs the web.")
        try:
            return jobs.start(q.query.strip(), q.model, llm_for(q.model), max_time=q.max_time, max_rounds=q.max_rounds,
                              category=q.category, continue_from=q.continue_from)
        except KeyError: raise HTTPException(404, "No such research report to continue from.")
        except RuntimeError as e: raise HTTPException(429, str(e))

    @r.get("/v1/research")
    async def library():
        return {"reports": jobs.library()}

    @r.get("/v1/research/{rid}")
    async def detail(rid: str):
        try: d = jobs.load(rid)
        except KeyError: d = None
        if d is None: raise HTTPException(404, "No such research report.")
        return d

    @r.post("/v1/research/{rid}/cancel")
    async def cancel(rid: str):
        return {"cancelled": jobs.cancel(rid)}

    @r.delete("/v1/research/{rid}")
    async def delete(rid: str):
        try: ok = jobs.delete(rid)
        except KeyError: ok = False
        if not ok: raise HTTPException(404, "No such research report.")
        return {"deleted": rid}
    return r
