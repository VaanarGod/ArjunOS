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
        XCTAssertEqual(s.tts.speed, 1.1)
        let jarvis = try XCTUnwrap(s.tts.kokoroVoices?.first)
        XCTAssertEqual(jarvis.id, "xm_jarvis"); XCTAssertEqual(jarvis.blend, "Fable 60% + Lewis 40%"); XCTAssertTrue(jarvis.picked)
        XCTAssertNil(george.blend)
    }

    func testRepliesAreSpokenInPiecesStartingWithTheFirstSentence() {
        let text = "Good evening. All systems are running normally. " + String(repeating: "This sentence keeps the reply going for a while. ", count: 12)
        let parts = VoicePlan.chunks(text)
        XCTAssertEqual(parts.first, "Good evening.")
        XCTAssertGreaterThan(parts.count, 2)
        XCTAssertTrue(parts.dropFirst().allSatisfy { $0.count <= 320 + 60 })
        XCTAssertEqual(parts.joined(separator: " "), text.trimmingCharacters(in: .whitespaces))
        XCTAssertEqual(VoicePlan.chunks("Hi. How can I help you today?"), ["Hi. How can I help you today?"])      // tiny first piece folded in
        XCTAssertEqual(VoicePlan.chunks("no punctuation at all"), ["no punctuation at all"])
        XCTAssertEqual(VoicePlan.chunks(""), [])
    }

    func testStreamingReplyIsSpokenSentenceBySentence() {
        var reply = "Good evening, sir"
        XCTAssertNil(VoicePlan.readyPiece(reply, from: 0, final: false))                       // no finished sentence yet
        reply += ". The weather is clear. And your"
        let first = VoicePlan.readyPiece(reply, from: 0, final: false)
        XCTAssertEqual(first?.text, "Good evening, sir.")                                       // the first sentence alone, to start early
        let second = VoicePlan.readyPiece(reply, from: first!.end, final: false)
        XCTAssertEqual(second?.text, " The weather is clear.")
        XCTAssertNil(VoicePlan.readyPiece(reply, from: second!.end, final: false))
        XCTAssertEqual(VoicePlan.readyPiece(reply + " meeting is at four", from: second!.end, final: true)?.text, " And your meeting is at four")
        let code = "Run this command now:\n```\nls -la. done.\n"
        XCTAssertEqual(VoicePlan.readyPiece(code, from: 0, final: false)?.text, "Run this command now:\n")   // nothing inside an open code block
        XCTAssertNil(VoicePlan.readyPiece(code, from: 22, final: false))
        XCTAssertNil(VoicePlan.readyPiece("Hi. ", from: 4, final: true))
    }
}
