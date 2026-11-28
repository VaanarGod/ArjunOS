import XCTest
@testable import JarvisCore

/// Agent studio: the wake-phrase matcher (port of Dodaios's WakeMatcher) and decoding of real bridge responses (Fixtures/studio.json).
final class StudioTests: XCTestCase {
    func testWakePhraseNeedsPrefixWhenConfiguredWithOne() {
        let m = WakePhraseMatcher("Hey Nova")
        XCTAssertNotNil(m.match("hey nova what's the weather"))
        XCTAssertNotNil(m.match("Okay, Nova."))                    // any known greeting counts
        XCTAssertNil(m.match("the nova launch was great"))        // the bare name in ordinary speech stays silent
        XCTAssertEqual(m.remainder("hey nova what's the weather"), "what's the weather")
        XCTAssertNotNil(m.match("hey nowa"))                       // one letter of recognition drift on a short name
        XCTAssertNil(m.match("hey mars"))
    }

    func testSingleWordPhraseAndSoundFolding() {
        let m = WakePhraseMatcher("Computer")
        XCTAssertNotNil(m.match("ok computer play music"))
        XCTAssertNotNil(WakePhraseMatcher("Hey Nico").match("hey nikko"))     // c/k and doubled letters fold together
        XCTAssertFalse(WakePhraseMatcher("  ").isValid)
        XCTAssertTrue(HandsFreeRules.isStop("Okay, stop listening."))
        XCTAssertFalse(HandsFreeRules.isStop("don't stop listening to music"))
    }

    func testDecodesRealBridgeResponses() throws {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "studio", withExtension: "json", subdirectory: "Fixtures"))
        let raw = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as! [String: Any]
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        func part<T: Decodable>(_ key: String, _ t: T.Type) throws -> T { try d.decode(T.self, from: JSONSerialization.data(withJSONObject: raw[key]!)) }
        let p = try part("prompt", PromptState.self)
        XCTAssertTrue(p.text.hasPrefix("You are ArjunOS")); XCTAssertTrue(p.config.enabled); XCTAssertFalse(p.customised)
        XCTAssertEqual(try part("agents", Specialist.self).name, "Writer")
        XCTAssertFalse(try part("agentList", SpecialistList.self).templates.isEmpty)
        let w = try part("whatsapp", WhatsAppStatus.self); XCTAssertFalse(w.enabled); XCTAssertFalse(w.running)
        XCTAssertEqual(try part("backends", BackendSettings.self).backend, "local")
        XCTAssertFalse(try part("settings", StudioSettings.self).scripts)
        XCTAssertTrue(try part("userModel", UserModelState.self).settings.auto)
        XCTAssertTrue(try part("built", ProposalList.self).settings.enabled)
        XCTAssertEqual(try part("importSources", ImportSources.self).sources.count, 5)
        XCTAssertTrue(try part("codingAgents", CodingAgents.self).agents.contains { $0.id == "arjun" && $0.installed })
    }
}
