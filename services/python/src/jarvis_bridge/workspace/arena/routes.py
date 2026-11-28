# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP routes: /v1/personas, /v1/group (group chat + debate, SSE), /v1/compare (side-by-side, SSE)."""
from __future__ import annotations
import json
from typing import AsyncIterator
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from ...inference.base import ChatMessage, collect
from ...security.redact import redact
from .personas import PersonaStore, EXPAND_PROMPT, system_prompt, persona_memory_note
from .group import run_group, MAX_PARTICIPANTS, MAX_DEBATE_ROUNDS
from .compare import CompareStore, run_compare, synthesis_messages

REF = r"^[^|]{1,200}\|[^|]{1,300}$"


class PersonaIn(BaseModel):
    id: str | None = Field(default=None, max_length=48)
    name: str = Field(min_length=1, max_length=60)
    system_prompt: str = Field(default="", max_length=8000)
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int = Field(default=4096, ge=64, le=65536)
    persona_memory_schema: str = Field(default="general", pattern="^(general|health)$")

class ActiveIn(BaseModel):
    id: str | None = None

class ExpandIn(BaseModel):
    model: str = Field(pattern=REF)
    name: str = Field(default="", max_length=60)
    notes: str = Field(default="", max_length=4000)

class GroupsIn(BaseModel):
    groups: list[dict] = Field(default_factory=list, max_length=50)

class Participant(BaseModel):
    model: str = Field(pattern=REF)
    persona: str | None = Field(default=None, max_length=48)
    name: str | None = Field(default=None, max_length=60)

class Turn(BaseModel):
    speaker: str = Field(max_length=48)
    content: str = Field(max_length=60_000)

class GroupIn(BaseModel):
    participants: list[Participant] = Field(min_length=2, max_length=MAX_PARTICIPANTS)
    transcript: list[Turn] = Field(default_factory=list, max_length=400)
    mode: str = Field(default="round-robin", pattern="^(round-robin|parallel)$")
    rounds: int = Field(default=1, ge=1, le=MAX_DEBATE_ROUNDS)
    conclude: bool = False

class CompareIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=60_000)
    models: list[str] = Field(min_length=2, max_length=4)
    blind: bool = True
    parallel: bool = True
    system: str | None = Field(default=None, max_length=8000)

class VoteIn(BaseModel):
    slot: int | None = Field(default=None, ge=0, le=3)

class SynthIn(BaseModel):
    model: str = Field(pattern=REF)
    prompt: str = Field(max_length=60_000)
    answers: list[str] = Field(min_length=2, max_length=4)


def _sse(gen) -> StreamingResponse:
    async def body() -> AsyncIterator[str]:
        try:
            async for ev in gen: yield "data: " + json.dumps(redact(ev)) + "\n\n"
        except Exception as e:
            yield "data: " + json.dumps({"error": {"kind": "internal", "message": f"{type(e).__name__}: {e}"[:300]}}) + "\n\n"
    return StreamingResponse(body(), media_type="text/event-stream")


def router(ws) -> APIRouter:
    r = APIRouter()
    personas: PersonaStore = ws.personas
    compares: CompareStore = ws.compares

    def opener(ref: str, **opts):
        key, _, model = ref.partition("|")
        prov = ws.svc.provider_for(key)
        return lambda msgs: prov.chat_stream(model, msgs, **opts)

    # ---- personas ----
    @r.get("/v1/personas")
    async def list_personas():
        a = personas.active
        return {"active": a["id"] if a else None, "personas": personas.all(), "groups": personas.groups()}

    @r.put("/v1/personas/active")
    async def set_active(q: ActiveIn):
        try: personas.set_active(q.id)
        except KeyError: raise HTTPException(404, "No such persona.")
        return {"active": q.id}

    @r.post("/v1/personas")
    async def save_persona(q: PersonaIn):
        try: return personas.save_template(**q.model_dump())
        except ValueError as e: raise HTTPException(422, str(e))

    @r.delete("/v1/personas/{pid}")
    async def delete_persona(pid: str):
        if not personas.delete(pid): raise HTTPException(404, "No such persona (built-in personas can't be deleted).")
        return {"deleted": pid}

    @r.delete("/v1/personas/{pid}/memory")
    async def forget_persona(pid: str):
        if personas.get(pid) is None: raise HTTPException(404, "No such persona.")
        personas.set_memory(pid, ""); return {"cleared": pid}

    @r.post("/v1/personas/expand")
    async def expand(q: ExpandIn):
        if not (q.name.strip() or q.notes.strip()): raise HTTPException(422, "Nothing to expand.")
        user = (f"Character name: {q.name}\n" if q.name else "") + (f"Notes: {q.notes}\n" if q.notes else "")
        text, _ = await collect(opener(q.model, temperature=0.8, max_tokens=500)([ChatMessage("system", EXPAND_PROMPT), ChatMessage("user", user)]))
        from ..textutil import strip_think
        return {"prompt": strip_think(text).strip()}

    @r.put("/v1/personas/groups")
    async def save_groups(q: GroupsIn):
        personas.save_groups(q.groups); return {"groups": personas.groups()}

    # ---- group chat / debate ----
    @r.post("/v1/group")
    async def group(q: GroupIn):
        people = []
        for i, p in enumerate(q.participants):
            pr = personas.get(p.persona) if p.persona else None
            if p.persona and pr is None: raise HTTPException(404, f"No such persona: {p.persona}")
            name = (p.name or (pr and (pr.get("character_name") or pr["name"])) or p.model.partition("|")[2].split("/")[-1].split(":")[0])[:60]
            prompt = "\n\n".join(x for x in (system_prompt(pr), persona_memory_note(pr)) if x) if pr else ""
            people.append({"id": f"p{i}", "name": name, "model": p.model, "prompt": prompt,
                           "temperature": pr["temperature"] if pr else None})
        names = [p["name"] for p in people]
        for p in people:                                                 # two "llama3" participants need distinct names
            if names.count(p["name"]) > 1: p["name"] = f"{p['name']} {p['id'][1:]}"
        for p in people: ws.svc.provider_for(p["model"].partition("|")[0])            # fail fast (404) on an unknown model
        def open_stream(p, msgs):
            opts = {"temperature": p["temperature"]} if p.get("temperature") is not None else {}
            return opener(p["model"], **opts)(msgs)
        async def gen():
            yield {"participants": [{"id": p["id"], "name": p["name"], "model": p["model"]} for p in people]}
            async for ev in run_group(open_stream, people, [t.model_dump() for t in q.transcript], mode=q.mode, rounds=q.rounds, conclude=q.conclude):
                yield ev
        return _sse(gen())

    # ---- compare ----
    @r.post("/v1/compare")
    async def compare(q: CompareIn):
        for m in q.models:
            if "|" not in m: raise HTTPException(422, "models must be 'endpoint|model' references")
            ws.svc.provider_for(m.partition("|")[0])
        rec = compares.start(q.prompt, q.models, q.blind)
        msgs = ([ChatMessage("system", q.system)] if q.system else []) + [ChatMessage("user", q.prompt)]
        async def gen():
            yield {"id": rec["id"], "slots": len(q.models), "blind": q.blind}
            async for ev in run_compare(lambda ref, m: opener(ref)(m), rec, msgs, parallel=q.parallel): yield ev
        return _sse(gen())

    @r.post("/v1/compare/{cid}/vote")
    async def vote(cid: str, q: VoteIn):
        try: return compares.vote(cid, q.slot)
        except KeyError: raise HTTPException(404, "No such comparison.")
        except ValueError as e: raise HTTPException(409, str(e))

    @r.post("/v1/compare/synthesize")
    async def synthesize(q: SynthIn):
        msgs = synthesis_messages(q.prompt, q.answers)
        async def gen():
            async for c in opener(q.model)(msgs):
                if c.delta: yield {"delta": c.delta}
            yield {"done": True}
        return _sse(gen())

    @r.get("/v1/compare/history")
    async def history(): return {"comparisons": compares.history()}

    @r.get("/v1/compare/scoreboard")
    async def scoreboard(): return {"models": compares.scoreboard()}

    @r.delete("/v1/compare/{cid}")
    async def delete(cid: str):
        if not compares.delete(cid): raise HTTPException(404, "No such comparison.")
        return {"deleted": cid}

    return r
