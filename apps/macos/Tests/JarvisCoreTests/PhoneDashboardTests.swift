import XCTest
@testable import JarvisCore

/// Phone dashboard and Tailscale JSON (fixtures written from the bridge's own handlers in tests: see .claude/IPHONE_UPGRADE.md).
final class PhoneDashboardTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures"), "missing fixture \(name)")
        return try Data(contentsOf: url)
    }
    private func decode<T: Decodable>(_ type: T.Type, _ name: String) throws -> T {
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(T.self, from: try fixture(name))
    }

    func testCompanionDashboardDecodes() throws {
        let s = try decode(CompanionStatusInfo.self, "companion_status")
        XCTAssertEqual(s.device, "iPhone"); XCTAssertTrue(s.shareActivity)
        XCTAssertEqual(s.tailscale.state, "connected"); XCTAssertEqual(s.voice.stt, "whisper")
        XCTAssertTrue(s.services.contains { $0.id == "models" && $0.on })
        let a = try decode(CompanionAgents.self, "companion_agents")
        XCTAssertEqual(a.agents.first?.name, "Writer")
        let act = try decode(CompanionActivity.self, "companion_activity")
        XCTAssertEqual(act.runningCount, 2); XCTAssertEqual(act.routines.first?.title, "Daily brief")
        let v = try decode(CompanionVoiceStatus.self, "companion_voice_status")
        XCTAssertTrue(v.stt.macReady); XCTAssertFalse(v.tts.macReady)
    }

    func testTailscaleDecodes() throws {
        let s = try decode(TailscaleStatus.self, "tailscale")
        XCTAssertTrue(s.connected); XCTAssertEqual(s.title, "Connected"); XCTAssertEqual(s.peers?.first?.name, "iphone")
        let cmds = try JSONDecoder.snakeForTests.decode([String: [TailscaleCommand]].self, from: try fixture("tailscale_commands"))["commands"] ?? []
        XCTAssertTrue(cmds.contains { $0.id == "down" && $0.changesSystem })
        XCTAssertTrue(cmds.contains { $0.id == "status" && !$0.changesSystem })
        let r = try decode(TailscaleRunResult.self, "tailscale_run_approval")
        XCTAssertEqual(r.needsApproval, true); XCTAssertNotNil(r.approvalId)
    }
}

private extension JSONDecoder {
    static var snakeForTests: JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }
}
