# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP routes: /v1/meetings (list, start a recording folder, finish → transcript + notes, retry, rename, delete, follow-up to-dos)."""
from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from .followups import FollowUps
from .service import MeetingError, Meetings

REF = r"^([^|]{1,200}\|[^|]{1,300})?$"


class StartIn(BaseModel):
    app: str = Field(default="Call", max_length=60)
    title: str = Field(default="", max_length=200)


class FinishIn(BaseModel):
    model: str = Field(default="", pattern=REF)


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class SavedItem(BaseModel):
    id: str = Field(pattern=r"^a\d{1,3}$")
    title: str = Field(default="", max_length=240)
    due: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class SavedIn(BaseModel):
    items: list[SavedItem] = Field(max_length=40)


def router(meetings: Meetings) -> APIRouter:
    r = APIRouter()

    def run(fn, *a, **k):
        try: return fn(*a, **k)
        except MeetingError as e: raise HTTPException(e.status, str(e))

    @r.get("/v1/meetings")
    async def listing(): return {"meetings": meetings.list()}

    @r.post("/v1/meetings", status_code=201)
    async def start(s: StartIn): return run(meetings.start, s.app, s.title)

    @r.get("/v1/meetings/{mid}")
    async def one(mid: str): return run(meetings.get, mid)

    @r.post("/v1/meetings/{mid}/finish")
    async def finish(mid: str, f: FinishIn): return run(meetings.finish, mid, f.model)

    @r.post("/v1/meetings/{mid}/retry")
    async def retry(mid: str, f: FinishIn): return run(meetings.finish, mid, f.model, retry=True)

    @r.patch("/v1/meetings/{mid}")
    async def rename(mid: str, b: RenameIn): return run(meetings.rename, mid, b.title)

    @r.delete("/v1/meetings/{mid}")
    async def delete(mid: str): run(meetings.delete, mid); return {"ok": True}

    follow = FollowUps(meetings._dir, meetings.clock)

    @r.get("/v1/meetings/{mid}/followups")
    async def followups(mid: str): return run(follow.get, mid)

    @r.post("/v1/meetings/{mid}/followups/saved")
    async def followups_saved(mid: str, b: SavedIn):
        """The app added these to Reminders after the user approved them; remember it so they aren't offered twice."""
        out = run(follow.mark_saved, mid, [i.model_dump() for i in b.items])
        meetings._log("followups_saved", mid, count=len(b.items))
        return out

    return r
