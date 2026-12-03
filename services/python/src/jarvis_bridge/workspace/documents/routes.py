# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/document/document_routes.py and the document edit/suggest tools (src/agent_tools/document_tools.py).
"""HTTP routes: /v1/documents (library, versions) and /v1/documents/{id}/ai (AI edits and suggestions, SSE)."""
from __future__ import annotations
import asyncio, json
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from ...inference.base import ChatMessage, task_opts
from ..research.utils import untrusted_context_message
from ..textutil import strip_think
from .store import DocStore, DocError
from . import protocol

REF = r"^[^|]{1,200}\|[^|]{1,300}$"


class DocIn(BaseModel):
    title: str = Field(default="Untitled", max_length=300)
    content: str = Field(default="", max_length=1_000_000)
    language: str = "markdown"


class DocSave(BaseModel):
    title: Optional[str] = Field(default=None, max_length=300)
    content: Optional[str] = Field(default=None, max_length=1_000_000)
    language: Optional[str] = None
    base_version: Optional[int] = None


class AiIn(BaseModel):
    model: str = Field(pattern=REF)
    instruction: str = Field(min_length=1, max_length=8000)
    mode: Literal["edit", "suggest"] = "edit"
    selection: Optional[str] = Field(default=None, max_length=60_000)
    base_version: int


class ApplyIn(BaseModel):
    find: str = Field(min_length=1, max_length=60_000)
    replace: str = Field(max_length=60_000)
    base_version: int


def router(ws, docs: DocStore) -> APIRouter:
    r = APIRouter()

    def run(fn):
        try: return fn()
        except DocError as e:
            if e.doc is not None: return JSONResponse({"detail": str(e), "document": e.doc}, status_code=e.status)
            raise HTTPException(e.status, str(e))

    @r.get("/v1/documents")
    async def library(archived: bool = False, q: str = ""):
        return {"documents": await asyncio.to_thread(docs.library, archived=archived, q=q[:200])}   # reads every document file

    @r.post("/v1/documents", status_code=201)
    async def create(q: DocIn):
        return run(lambda: docs.create(q.title, q.content, q.language))

    @r.get("/v1/documents/{did}")
    async def get(did: str):
        from .store import view
        return run(lambda: view(docs.get(did)))

    @r.put("/v1/documents/{did}")
    async def save(did: str, q: DocSave):
        return run(lambda: docs.save(did, content=q.content, title=q.title, language=q.language, base_version=q.base_version))

    @r.post("/v1/documents/{did}/archive")
    async def archive(did: str, archived: bool = True):
        return run(lambda: docs.set_archived(did, archived))

    @r.delete("/v1/documents/{did}")
    async def delete(did: str):
        run(lambda: docs.delete(did)); return {"deleted": did}

    @r.get("/v1/documents/{did}/versions")
    async def versions(did: str):
        return run(lambda: {"versions": docs.versions(did)})

    @r.get("/v1/documents/{did}/versions/{n}")
    async def version(did: str, n: int):
        return run(lambda: docs.version(did, n))

    @r.post("/v1/documents/{did}/restore/{n}")
    async def restore(did: str, n: int):
        return run(lambda: docs.restore(did, n))

    @r.post("/v1/documents/{did}/apply")
    async def apply(did: str, q: ApplyIn):
        """Accept one suggestion card: the same exact-unique-match rule as an AI edit."""
        def go():
            d = docs.get(did)
            if d["version"] != q.base_version: raise DocError(409, "This document changed since the suggestion was made.", {k: v for k, v in d.items() if k != "versions"})
            res = protocol.apply_edits(d["content"], [{"find": q.find, "replace": q.replace}], language=d["language"])
            if not res["ok"]: raise DocError(409, "That text is no longer in the document (or appears more than once).")
            return docs.save(did, content=res["content"], base_version=d["version"], source="ai", note="Accepted suggestion")
        return run(go)

    @r.post("/v1/documents/{did}/ai")
    async def ai(did: str, q: AiIn):
        try: d = docs.get(did)
        except DocError as e: raise HTTPException(e.status, str(e))
        if d["version"] != q.base_version: raise HTTPException(409, "Save or reload the document first; it changed since you opened it.")
        key, _, model = q.model.partition("|")
        prov = ws.svc.provider_for(key)
        ask = q.instruction.strip()
        if q.mode == "suggest": ask = "Suggest improvements (use suggest_document; do not apply them): " + ask
        if q.selection: ask += "\n\nApply this only to the selected text:\n" + q.selection
        doc_msg = untrusted_context_message("active editor document", "Active document:\n" f"Title: {d['title']}\n" f"Language: {d['language']}\n"
                                            "Content with line numbers. The number and tab are reference-only and are not part of the document:\n"
                                            + protocol.numbered(d["content"]))
        msgs = [ChatMessage("system", protocol.EDIT_SYSTEM), ChatMessage(doc_msg["role"], doc_msg["content"]), ChatMessage("user", ask)]

        async def sse():
            out = []
            try:
                async for c in prov.chat_stream(model, msgs, **task_opts(8192, temperature=0.2)):
                    if c.delta:
                        out.append(c.delta); yield f"data: {json.dumps({'delta': c.delta})}\n\n"
                    if getattr(c, "error", None): yield f"data: {json.dumps({'error': c.error})}\n\n"
            except Exception as e:                                       # shown to the user
                yield f"data: {json.dumps({'error': {'kind': 'model', 'message': str(e)[:300]}})}\n\n"; return
            text = strip_think("".join(out))
            final: dict = {"done": True}
            sugg = protocol.parse_suggest_blocks(text)
            edits = protocol.parse_edit_blocks(text) if not sugg else []
            rewrite = protocol.parse_update_block(text) if not (sugg or edits) else None
            try:
                if sugg:
                    final.update(action="suggest", suggestions=sugg)
                elif edits:
                    res = protocol.apply_edits(d["content"], edits, language=d["language"])
                    if res["ok"]:
                        doc = docs.save(did, content=res["content"], base_version=d["version"], source="ai", note=f"AI edit ({res['applied']} change(s)): {q.instruction[:80]}")
                        final.update(action="edit", applied=res["applied"], document=doc, previous=d["content"])
                    else:
                        final.update(action="failed", invalid=res.get("invalid"), error=res.get("error") or "Some FIND text didn't match the document exactly, so nothing was changed.")
                elif rewrite is not None:
                    doc = docs.save(did, content=rewrite, base_version=d["version"], source="ai", note=f"AI rewrite: {q.instruction[:80]}")
                    final.update(action="rewrite", document=doc, previous=d["content"])
                else:
                    final.update(action="none", reply=text.strip()[:4000])
            except DocError as e:
                final.update(action="failed", error=str(e))
            yield f"data: {json.dumps(final)}\n\n"
        return StreamingResponse(sse(), media_type="text/event-stream")
    return r
