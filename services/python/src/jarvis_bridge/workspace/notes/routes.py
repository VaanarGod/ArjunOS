# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/note/note_routes.py (single user: no sharing, uploads or agent undo).
"""HTTP routes: /v1/notes."""
from __future__ import annotations
from typing import Optional
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from .store import NoteStore, NoteError


class NoteIn(BaseModel):
    title: str = Field(default="", max_length=500)
    content: Optional[str] = Field(default=None, max_length=200_000)
    items: Optional[list] = Field(default=None, max_length=1000)
    note_type: str = "note"
    color: Optional[str] = None
    label: Optional[str] = Field(default=None, max_length=60)
    pinned: bool = False
    due_date: Optional[str] = None
    repeat: str = "none"


class NotePatch(BaseModel):
    title: Optional[str] = Field(default=None, max_length=500)
    content: Optional[str] = Field(default=None, max_length=200_000)
    items: Optional[list] = Field(default=None, max_length=1000)
    note_type: Optional[str] = None
    color: Optional[str] = None
    label: Optional[str] = Field(default=None, max_length=60)
    pinned: Optional[bool] = None
    archived: Optional[bool] = None
    due_date: Optional[str] = None
    repeat: Optional[str] = None
    base_updated_at: Optional[str] = None


class ToggleIn(BaseModel):
    text: Optional[str] = None
    done: Optional[bool] = None


class AppendIn(BaseModel):
    text: str = Field(max_length=2000)
    indent: int = Field(default=0, ge=0, le=3)


class ReorderIn(BaseModel):
    ids: list[str] = Field(max_length=5000)


def router(notes: NoteStore) -> APIRouter:
    r = APIRouter()

    def run(fn):
        try: return fn()
        except NoteError as e:
            if e.note is not None: return JSONResponse({"detail": str(e), "note": e.note}, status_code=e.status)
            raise HTTPException(e.status, str(e))

    @r.get("/v1/notes")
    async def list_notes(archived: bool = False, q: str = "", label: str = ""):
        notes.rearm_repeating()
        return {"notes": notes.list(archived=archived, q=q[:200], label=label[:60]), "labels": notes.labels()}

    @r.get("/v1/notes/tasks")
    async def open_tasks():
        return {"tasks": notes.open_tasks(200)}

    @r.post("/v1/notes", status_code=201)
    async def create(q: NoteIn):
        return run(lambda: notes.create(**q.model_dump()))

    @r.post("/v1/notes/reorder")
    async def reorder(q: ReorderIn):
        notes.reorder(q.ids); return {"ok": True}

    @r.get("/v1/notes/{nid}")
    async def get(nid: str):
        from .store import view
        return run(lambda: view(notes.get(nid)))

    @r.patch("/v1/notes/{nid}")
    async def patch(nid: str, q: NotePatch):
        d = q.model_dump(exclude_unset=True); base = d.pop("base_updated_at", None)
        return run(lambda: notes.update(nid, d, base_updated_at=base))

    @r.delete("/v1/notes/{nid}")
    async def delete(nid: str):
        run(lambda: notes.delete(nid)); return {"deleted": nid}

    @r.post("/v1/notes/{nid}/items/{index}/toggle")
    async def toggle(nid: str, index: int, q: ToggleIn):
        return run(lambda: notes.toggle(nid, index, text=q.text, done=q.done))

    @r.post("/v1/notes/{nid}/items")
    async def append(nid: str, q: AppendIn):
        return run(lambda: notes.append(nid, q.text, q.indent))

    @r.get("/v1/notes/{nid}/versions")
    async def versions(nid: str):
        return run(lambda: {"versions": notes.versions(nid)})

    @r.post("/v1/notes/{nid}/versions/{vid}/restore")
    async def restore(nid: str, vid: str):
        return run(lambda: notes.restore(nid, vid))
    return r
