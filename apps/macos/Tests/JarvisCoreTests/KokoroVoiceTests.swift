import XCTest
@testable import JarvisCore

/// Decodes the bridge's real /v1/voice/status with Kokoro installed (Fixtures/voice_status_kokoro.json, from voice/engines.py status()).
final class KokoroVoiceTests: XCTestCase {
    func testVoiceStatusWithKokoroDecodes() throws {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "voice_status_kokoro", withExtension: "json", subdirectory: "Fixtures"))
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let s = try d.decode(VoiceStatus.self, from: Data(contentsOf: url))
        XCTAssertEqual(s.tts.active, "kokoro")
        XCTAssertEqual(s.tts.kokoroVoice, "bm_george")
        XCTAssertEqual(s.tts.engine("kokoro")?.ready, true)
        let george = try XCTUnwrap(s.tts.kokoroVoices?.first { $0.id == "bm_george" })
        XCTAssertTrue(george.picked); XCTAssertEqual(george.language, "English (UK)"); XCTAssertEqual(george.sid, 26)
        XCTAssertNil(s.stt.kokoroVoices)
    }
}
