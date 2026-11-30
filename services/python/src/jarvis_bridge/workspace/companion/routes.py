# SPDX-License-Identifier: AGPL-3.0-only
# Main-bridge (loopback-only) controls for Odysseus-style companion pairing.
"""HTTP routes: /v1/companion (only reachable from the Mac app, never from the phone listener)."""
from __future__ import annotations
from typing import Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field


class ConfigIn(BaseModel):
    enabled: bool
    port: Optional[int] = Field(default=None, ge=1024, le=65535)
    share_activity: Optional[bool] = None


class PairIn(BaseModel):
    name: str = Field(default="Phone", max_length=60)
    host: Optional[str] = Field(default=None, max_length=253)


def router(companion) -> APIRouter:
    r = APIRouter()

    @r.get("/v1/companion")
    async def status(): return companion.status()

    @r.put("/v1/companion")
    async def configure(c: ConfigIn): return await companion.configure(c.enabled, c.port, c.share_activity)

    @r.post("/v1/companion/pair")
    async def pair(p: PairIn):
        if not companion.enabled: raise HTTPException(409, "Turn on remote access first.")
        try: return companion.pair(p.name, p.host)
        except ValueError as e: raise HTTPException(409, str(e))

    @r.delete("/v1/companion/devices/{tid}")
    async def revoke(tid: str):
        if not companion.revoke(tid): raise HTTPException(404, "No such device.")
        return {"removed": tid}

    return r
