# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/hwfit_routes.py (/api/hwfit/system and /api/hwfit/models) for this Mac and Ollama; downloads go
# through the ArjunOS download manager, so the user consents in the app's download sheet before anything is pulled.
"""HTTP routes: /v1/cookbook."""
from __future__ import annotations
import asyncio
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException
from .fit import rank_models
from .hardware import detect_system
from . import catalog

GB = 1_000_000_000


def download_item(tag: str):
    """A download-manager item for one Ollama tag (created on demand so the downloads list only shows what you picked)."""
    from ...downloads.manager import Item
    r = catalog.by_name().get(tag)
    if r is None: return None
    approx = int((r["parameters_raw"] / 1e9) * 0.6 * GB) + 200_000_000           # Q4_K_M weights + metadata; Ollama decides
    return Item(f"cookbook.{tag}", "ollama", f"{tag} (Ollama)", "chat", r["license"], approx, model=tag, homepage=r["homepage"],
                note=r["description"] + " Recommended by the model cookbook for this Mac. Runs in Ollama.")


def router(ws) -> APIRouter:
    r = APIRouter()

    def downloads():
        return getattr(ws.svc, "downloads", None)

    @r.get("/v1/cookbook")
    async def recommend(use_case: Optional[Literal["general", "chat", "coding", "reasoning", "multimodal"]] = None,
                        limit: int = 30, fit_only: bool = True, sort: str = "score", search: str = "", fresh: bool = False):
        system = await asyncio.to_thread(detect_system, fresh)
        rows = rank_models(system, use_case=use_case, limit=max(1, min(limit, 100)), search=search[:80] or None,
                           sort=sort if sort in ("score", "params", "speed", "vram", "context") else "score", fit_only=fit_only)
        dm = downloads()
        installed = await dm.ollama_models() if dm else set()
        meta = catalog.by_name()
        for row in rows:
            m = meta.get(row["name"], {})
            row.update(license=m.get("license", ""), description=m.get("description", ""), homepage=m.get("homepage", ""),
                       installed=row["name"] in installed, download_id=f"cookbook.{row['name']}")
        return {"system": system, "models": rows, "offline": ws.offline, "ollama": bool(dm and dm._ollama_url())}

    @r.post("/v1/cookbook/{tag}/prepare")
    async def prepare(tag: str):
        """Register the tag with the download manager and return its id; the app then shows its consent sheet."""
        dm = downloads()
        if dm is None: raise HTTPException(503, "Downloads aren't available in this build.")
        it = download_item(tag[:100])
        if it is None: raise HTTPException(404, "That model isn't in the cookbook.")
        existing = next((i for i in dm.catalog.values() if i.kind == "ollama" and i.model == it.model), None)
        if existing: return {"download_id": existing.id}
        dm.add([it]); return {"download_id": it.id}
    return r
