import XCTest
@testable import JarvisCore

/// Contract tests for the features added after the first release (fixtures come from the real bridge: scripts/gen_fixtures.py).
final class FeatureContractTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures"), "missing fixture \(name)")
        return try Data(contentsOf: url)
    }
    private func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(T.self, from: data)
    }

    // MARK: semantic search
    func testSemanticStatusOffByDefault() throws {
        let s = try decode(SemanticStatus.self, fixture("semantic_status"))
        XCTAssertEqual(s.mode, "off"); XCTAssertEqual(s.state, "off"); XCTAssertNil(s.model); XCTAssertEqual(s.chosen, "")
        XCTAssertEqual(s.memory.embedded, 0); XCTAssertNotNil(s.indexes["knowledge"] ?? nil)
        XCTAssertEqual(s.summary, "Semantic search is off.")
    }
    func testSemanticStatusOnSummaryCountsProgress() throws {
        let json = """
        {"mode":"auto","state":"on","detail":"Using nomic-embed-text (chosen automatically).","offer":null,"chosen":"","model":"127.0.0.1:11434|nomic-embed-text",
         "model_name":"nomic-embed-text","auto_picked":true,"available":true,"dims":768,"last_error":null,
         "memory":{"by_status":{"embedded":4,"pending":1},"embedded":4,"pending":1,"failed":0,"model":"x"},
         "indexes":{"knowledge":{"chunks":10,"vectors":6,"pending":4},"obsidian":null},"last_pass":null}
        """
        let s = try decode(SemanticStatus.self, Data(json.utf8))
        XCTAssertEqual(s.summary, "Using nomic-embed-text (chosen automatically). Indexing… 10 done, 5 to go.")
        XCTAssertEqual(s.dims, 768); XCTAssertTrue(s.autoPicked)
    }

    // MARK: downloads
    func testDownloadsOverview() throws {
        let o = try decode(DownloadsOverview.self, fixture("downloads"))
        let it = try XCTUnwrap(o.items.first { $0.id == "ollama.nomic-embed-text" })
        XCTAssertEqual(it.kind, "ollama"); XCTAssertEqual(it.license, "Apache-2.0"); XCTAssertFalse(it.installed); XCTAssertNil(it.job)
        XCTAssertEqual(it.source, "Ollama library (pulled by Ollama on this Mac)")
        XCTAssertFalse(o.offline); XCTAssertEqual(o.modelsDir, "STATE/models")
    }
    func testDownloadJobProgress() throws {
        let j = try decode(DownloadJob.self, Data(#"{"item":"x","state":"running","done_bytes":50,"total_bytes":200,"status":"pulling","error":null,"started":0,"finished":null}"#.utf8))
        XCTAssertEqual(j.fraction ?? 0, 0.25, accuracy: 1e-9); XCTAssertTrue(j.active)
        let unknown = try decode(DownloadJob.self, Data(#"{"item":"x","state":"done","done_bytes":5,"total_bytes":null,"status":"","error":null}"#.utf8))
        XCTAssertNil(unknown.fraction); XCTAssertFalse(unknown.active)
        let file = DownloadItem(id: "a", kind: "file", title: "t", purpose: "p", license: "MIT", size: 1, model: "", url: "https://huggingface.co/x/y",
                                homepage: "", note: "", minRamGb: 0, installed: false, storedAt: "", job: nil)
        XCTAssertEqual(file.source, "huggingface.co")
    }
    func testByteText() {
        XCTAssertEqual(ByteText.of(274_000_000), "274 MB"); XCTAssertEqual(ByteText.of(2_500_000_000), "2.5 GB"); XCTAssertEqual(ByteText.of(12), "12 bytes")
    }
}

final class ContextInfoTests: XCTestCase {
    func testContextInfoFromTheRealBridge() throws {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "context_info", withExtension: "json", subdirectory: "Fixtures"))
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let c = try d.decode(ContextInfo.self, from: Data(contentsOf: url))
        XCTAssertEqual(c.contextLength, 8192); XCTAssertEqual(c.window, 8192); XCTAssertEqual(c.numCtx, 8192); XCTAssertEqual(c.cap, 8192)
        XCTAssertNotNil(c.roomChars)
        XCTAssertTrue(c.summary(modelName: "llama3.2:3b").hasPrefix("llama3.2:3b: 8,192-token window."))
        var unknown = c; unknown.window = nil
        XCTAssertTrue(unknown.summary(modelName: "m").contains("doesn't report"))
        var capped = c; capped.contextLength = 131072
        XCTAssertTrue(capped.summary(modelName: "m").contains("supports 131,072"))
    }
}
