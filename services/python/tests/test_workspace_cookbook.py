# SPDX-License-Identifier: AGPL-3.0-only
"""Model cookbook (Odysseus hwfit): ranking for real Mac sizes, and handing a pick to the consent-gated download manager."""
import asyncio
from jarvis_bridge.workspace.cookbook import catalog, routes as cb_routes
from jarvis_bridge.workspace.cookbook.fit import rank_models
from jarvis_bridge.workspace.cookbook.hardware import _detect_apple_silicon


def mac(total, vram):
    return {"total_ram_gb": total, "available_ram_gb": total * 0.6, "cpu_cores": 10, "cpu_name": "Apple M2 Pro", "cpu_arch": "arm64",
            "platform": "darwin", "has_gpu": True, "gpu_name": "Apple M2 Pro", "gpu_vram_gb": vram, "gpu_count": 1, "gpu_cores": 19,
            "gpus": [{"index": 0, "name": "Apple M2 Pro", "vram_gb": vram}], "gpu_groups": [], "homogeneous": True,
            "backend": "metal", "unified_memory": True}


def test_catalog_rows_are_pullable_tags():
    rows = catalog.hwfit_rows()
    names = {r["name"] for r in rows}
    assert "qwen3:8b" in names and "llama3.2-vision:11b" in names and "llama3.2:11b" not in names
    assert all(r["license"] and r["context_length"] > 0 and r["parameters_raw"] > 0 for r in rows)
    assert catalog.by_name()["mixtral:8x7b"]["is_moe"]


def test_small_mac_gets_small_models_and_big_mac_gets_big_ones():
    small = rank_models(mac(8, 5.4), limit=50, fit_only=True)
    assert small and all(r["required_gb"] <= 8 for r in small)
    assert not any(r["name"].startswith("llama3.1:70b") for r in small)
    big = rank_models(mac(128, 102), limit=100, fit_only=True)
    assert any(r["params_b"] >= 70 for r in big)
    coding = rank_models(mac(32, 24), use_case="coding", limit=3, fit_only=True)
    assert all(r["use_case"] == "coding" for r in coding)


def test_apple_detection_is_mac_only(monkeypatch):
    import jarvis_bridge.workspace.cookbook.hardware as hw
    monkeypatch.setattr(hw.platform, "system", lambda: "Linux")
    assert _detect_apple_silicon() is None


def test_prepare_registers_an_ollama_item(tmp_path):
    from jarvis_bridge.downloads.manager import DownloadManager
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    class Svc: pass
    class WS: offline = False
    svc = Svc(); svc.downloads = DownloadManager(tmp_path, [], ollama_url=lambda: None)
    ws = WS(); ws.svc = svc
    app = FastAPI(); app.include_router(cb_routes.router(ws)); c = TestClient(app)
    r = c.post("/v1/cookbook/qwen3:8b/prepare"); assert r.status_code == 200
    did = r.json()["download_id"]; it = svc.downloads.item(did)
    assert it.kind == "ollama" and it.model == "qwen3:8b" and it.license == "Apache-2.0"
    assert c.post("/v1/cookbook/qwen3:8b/prepare").json()["download_id"] == did          # no duplicates
    assert c.post("/v1/cookbook/not-a-model:1b/prepare").status_code == 404
    got = c.get("/v1/cookbook?use_case=coding&limit=5").json()
    assert got["models"] and all("download_id" in m and "license" in m for m in got["models"]) and got["ollama"] is False
