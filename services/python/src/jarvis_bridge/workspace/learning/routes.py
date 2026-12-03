# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP routes: /v1/learning (automatic memory + skills switches) and /v1/skills (the skill library)."""
from __future__ import annotations
import asyncio
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from .service import Learning


class LearningReq(BaseModel):
    auto_memory: bool | None = None
    auto_skills: bool | None = None
    skill_review: bool | None = None
    use_skills: bool | None = None

class SkillNew(BaseModel):
    title: str = Field(min_length=2, max_length=80)
    when_to_use: str = Field(default="", max_length=600)
    steps: list[str] = Field(default_factory=list, max_length=12)
    tags: list[str] = Field(default_factory=list, max_length=8)

class SkillPatch(BaseModel):
    status: str | None = Field(default=None, pattern="^(draft|published|disabled)$")

class SkillText(BaseModel):
    markdown: str = Field(min_length=10, max_length=40_000)


def router(learning: Learning) -> APIRouter:
    r = APIRouter()

    @r.get("/v1/learning")
    async def status(): return {**learning.config, "last": learning.last, "skills": len(await asyncio.to_thread(learning.skills.load_all))}

    @r.put("/v1/learning")
    async def configure(q: LearningReq): return learning.configure(**q.model_dump())

    @r.get("/v1/skills")
    async def skills(): return {"skills": await asyncio.to_thread(learning.skills.load_all)}

    @r.post("/v1/skills")
    async def add(q: SkillNew):
        if not [s for s in q.steps if s.strip()]: raise HTTPException(422, "A skill needs at least one step.")
        return learning.skills.add(title=q.title, problem=q.when_to_use, steps=[s for s in q.steps if s.strip()], tags=q.tags,
                                   source="user", confidence=1.0, status="published")

    @r.get("/v1/skills/{name}")
    async def one(name: str):
        sk = learning.skills.get(name)
        if sk is None: raise HTTPException(404, "No such skill.")
        return {"skill": next(s for s in learning.skills.load_all() if s["name"] == name), "markdown": learning.skills.markdown(name)}

    @r.put("/v1/skills/{name}")
    async def save(name: str, q: SkillText):
        try: return learning.skills.save_markdown(name, q.markdown)
        except KeyError: raise HTTPException(404, "No such skill.")
        except ValueError as e: raise HTTPException(422, str(e))

    @r.patch("/v1/skills/{name}")
    async def patch(name: str, q: SkillPatch):
        try: return learning.skills.update(name, status=q.status)
        except KeyError: raise HTTPException(404, "No such skill.")

    @r.delete("/v1/skills/{name}")
    async def delete(name: str):
        if not learning.skills.delete(name): raise HTTPException(404, "No such skill.")
        return {"deleted": name}

    return r
