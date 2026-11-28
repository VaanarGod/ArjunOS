# SPDX-License-Identifier: AGPL-3.0-only
"""HTTP routes for hosted models: /v1/cloud/..."""
from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from ...inference.base import ProviderError
from .service import CloudError, CloudService
from .presets import endpoint_key


class ConnectReq(BaseModel):
    api_key: str = Field(min_length=8, max_length=400)
    base_url: str | None = Field(default=None, max_length=300)
    label: str | None = Field(default=None, max_length=60)

class EnableReq(BaseModel):
    enabled: bool

class PrivacyReq(BaseModel):
    share_personal_context: bool


def router(cloud: CloudService) -> APIRouter:
    r = APIRouter()

    @r.get("/v1/cloud")
    async def status(): return cloud.status()

    @r.put("/v1/cloud/providers/{pid}")
    async def connect(pid: str, q: ConnectReq):
        try: c = cloud.connect(pid, q.api_key, base_url=q.base_url, label=q.label)
        except CloudError as e: raise HTTPException(422, str(e))
        except OSError as e: raise HTTPException(500, str(e))
        test = await cloud.test(pid)
        return {"id": c.id, "endpoint": endpoint_key(c.id), "label": c.label, "test": test}

    @r.patch("/v1/cloud/providers/{pid}")
    async def enable(pid: str, q: EnableReq):
        try: cloud.set_enabled(pid, q.enabled)
        except CloudError as e: raise HTTPException(404, str(e))
        return {"id": pid, "enabled": q.enabled}

    @r.delete("/v1/cloud/providers/{pid}")
    async def disconnect(pid: str):
        if not cloud.disconnect(pid): raise HTTPException(404, "That provider isn't connected.")
        return {"removed": pid}

    @r.post("/v1/cloud/providers/{pid}/test")
    async def test(pid: str): return await cloud.test(pid)

    @r.put("/v1/cloud/privacy")
    async def privacy(q: PrivacyReq):
        cloud.set_share_personal_context(q.share_personal_context)
        return {"share_personal_context": cloud.share_personal_context}

    @r.get("/v1/cloud/models")
    async def models():
        out = []
        for key in cloud.usable_keys():
            try: ms = await cloud.list_models(key)
            except ProviderError as e: out.append({"endpoint": key, "error": e.as_dict()}); continue
            out += [{"endpoint": key, "id": m.id, "context_length": m.context_length, "local": False} for m in ms]
        return out

    return r
