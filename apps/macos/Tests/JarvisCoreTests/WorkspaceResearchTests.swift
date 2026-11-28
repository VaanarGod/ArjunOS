// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Workspace → Research: the JSON the bridge sends while a report runs and after it finishes.
final class WorkspaceResearchTests: XCTestCase {
    private func decoder() -> JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testRunningReportDecodes() throws {
        let json = #"{"id":"0123456789abcdef","query":"Rust 2.0?","model":"local|qwen3:32b","status":"running","progress":{"phase":"searching","round":1,"queries":1,"query_preview":"rust 2.0 release","total_sources":0},"report":null,"error":null,"started_at":1.0,"completed_at":null,"parent":null,"stats":{},"findings":[],"navigation":[],"sources":[]}"#
        let r = try decoder().decode(ResearchReport.self, from: Data(json.utf8))
        XCTAssertTrue(r.isRunning); XCTAssertEqual(r.progress?.queryPreview, "rust 2.0 release"); XCTAssertNil(r.report)
    }

    func testFinishedReportAndLibraryDecode() throws {
        let json = #"{"id":"0123456789abcdef","query":"q","model":"local|m","status":"done","progress":{"phase":"writing","total_sources":2,"total_findings":2},"report":"Research Summary","error":null,"started_at":1.0,"completed_at":2.0,"parent":null,"raw_report":"x","stats":{"Rounds":1,"Model":"m"},"findings":[{"url":"https://a.org","title":"A","summary":"s","evidence":"e"}],"navigation":[{"tool":"web_search","query":"q","status":"ok"}],"sources":[{"url":"https://a.org","title":"A"}]}"#
        let r = try decoder().decode(ResearchReport.self, from: Data(json.utf8))
        XCTAssertFalse(r.isRunning); XCTAssertEqual(r.sources?.first?.url, "https://a.org"); XCTAssertEqual(r.findings?.count, 1)
        let lib = try decoder().decode(ResearchLibrary.self, from: Data(#"{"reports":[{"id":"0123456789abcdef","query":"q","status":"done","model":"local|m","started_at":1.0,"completed_at":2.0,"parent":null,"sources":1}]}"#.utf8))
        XCTAssertEqual(lib.reports.first?.sources, 1)
    }

    func testStartBodyUsesSnakeCaseAndOmitsEmptyOptionals() throws {
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: e.encode(BridgeClient.ResearchBody(query: "q?", model: "a|b", continueFrom: "0123456789abcdef"))) as? [String: Any])
        XCTAssertEqual(obj["max_rounds"] as? Int, 0); XCTAssertEqual(obj["max_time"] as? Int, 300)
        XCTAssertEqual(obj["continue_from"] as? String, "0123456789abcdef"); XCTAssertNil(obj["category"])
    }
}
