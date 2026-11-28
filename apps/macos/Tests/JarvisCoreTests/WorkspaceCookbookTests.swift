// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Workspace → Cookbook: the ranked list the bridge sends (copied from the live Python endpoint).
final class WorkspaceCookbookTests: XCTestCase {
    func testCookbookResultDecodes() throws {
        let json = #"""
        {"system": {"total_ram_gb": 32, "available_ram_gb": 19.2, "cpu_cores": 10, "cpu_name": "Apple M2 Pro", "cpu_arch": "arm64", "platform": "darwin", "has_gpu": true, "gpu_name": "Apple M2 Pro", "gpu_vram_gb": 24, "gpu_count": 1, "gpu_cores": 19, "gpus": [{"index": 0, "name": "Apple M2 Pro", "vram_gb": 24}], "gpu_groups": [], "homogeneous": true, "backend": "metal", "unified_memory": true}, "models": [{"name": "deepseek-coder-v2:16b", "provider": "DeepSeek", "parameter_count": "15.7B", "params_b": 15.7, "is_moe": true, "use_case": "coding", "fit_level": "perfect", "run_mode": "gpu", "quant": "Q4_K_M", "context": 163840, "required_gb": 12.8, "speed_tps": 73.3, "score": 85.3, "scores": {"quality": 70.0, "speed": 100, "fit": 91.9, "context": 100}, "gguf_sources": [], "context_length": 163840, "release_date": "", "target_context": null, "license": "DeepSeek Model License", "description": "DeepSeek Coder V2 code MoE.", "homepage": "https://ollama.com/library/deepseek-coder-v2", "installed": false, "download_id": "cookbook.deepseek-coder-v2:16b"}], "offline": false, "ollama": true}
        """#
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let r = try d.decode(CookbookResult.self, from: Data(json.utf8))
        XCTAssertEqual(r.system.gpuVramGb, 24); XCTAssertEqual(r.system.unifiedMemory, true)
        let m = try XCTUnwrap(r.models.first)
        XCTAssertEqual(m.id, "deepseek-coder-v2:16b"); XCTAssertEqual(m.fitLevel, "perfect"); XCTAssertEqual(m.scores.speed, 100)
        XCTAssertEqual(m.downloadId, "cookbook.deepseek-coder-v2:16b"); XCTAssertFalse(m.installed); XCTAssertTrue(r.ollama)
    }
}
