import XCTest
@testable import JarvisCore

/// Decodes the bridge's real /v1/voice/whisper-installs answer (Fixtures/whisper_installs.json, from scripts/gen_fixtures.py).
final class WhisperInstallsTests: XCTestCase {
    func testDecodesTheRealAnswer() throws {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "whisper_installs", withExtension: "json", subdirectory: "Fixtures"))
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let w = try d.decode(WhisperInstalls.self, from: Data(contentsOf: url))
        XCTAssertEqual(w.items.count, 1)
        XCTAssertEqual(w.items[0].name, "ggml base.en"); XCTAssertEqual(w.items[0].source, "ArjunOS"); XCTAssertFalse(w.items[0].inUse)
        XCTAssertEqual(w.totalBytes, 1000); XCTAssertEqual(w.counts["model"], 1)
        XCTAssertEqual(w.groups.map(\.0), ["Model"])
    }
}
