// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Workspace → Compare, Group debate, Personas: JSON copied from the Python bridge, and the bodies the app sends.
final class WorkspaceArenaTests: XCTestCase {
    private func decoder() -> JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }
    private func encoded<T: Encodable>(_ v: T) throws -> [String: Any] {
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase
        return try XCTUnwrap(JSONSerialization.jsonObject(with: e.encode(v)) as? [String: Any])
    }

    func testPersonaListDecodes() throws {
        let json = #"""
        {"active": null, "personas": [{"id": "code_analyze", "name": "Code Analyze", "character_name": "", "system_prompt": "You are a code analyzer.", "temperature": 0.2, "max_tokens": 8000, "builtin": true, "persona_memory": "", "persona_memory_schema": "general"}], "groups": [{"name": "Panel", "participants": [{"model": "127.0.0.1:11434|qwen3:8b", "persona": "reason", "name": null}], "mode": "round-robin", "rounds": 2}]}
        """#
        let l = try decoder().decode(PersonaList.self, from: Data(json.utf8))
        XCTAssertNil(l.active)
        XCTAssertEqual(l.personas.first?.id, "code_analyze"); XCTAssertEqual(l.personas.first?.maxTokens, 8000)
        XCTAssertTrue(l.personas[0].builtin); XCTAssertEqual(l.personas[0].personaMemorySchema, "general")
        XCTAssertEqual(l.groups.first?.participants.first?.persona, "reason"); XCTAssertEqual(l.groups.first?.rounds, 2)
    }

    func testClearingActivePersonaSendsExplicitNull() throws {
        let obj = try encoded(BridgeClient.ActiveBody(id: nil))
        XCTAssertTrue(obj.keys.contains("id")); XCTAssertTrue(obj["id"] is NSNull)
    }

    func testTieVoteSendsExplicitNull() throws {
        XCTAssertTrue(try encoded(BridgeClient.VoteBody(slot: nil))["slot"] is NSNull)
        XCTAssertEqual(try encoded(BridgeClient.VoteBody(slot: 1))["slot"] as? Int, 1)
    }

    func testCompareEventsDecode() throws {
        let d = decoder()
        let head = try d.decode(CompareEvent.self, from: Data(#"{"id":"c1","slots":2,"blind":true}"#.utf8))
        XCTAssertEqual(head.id, "c1"); XCTAssertEqual(head.slots, 2)
        let start = try d.decode(CompareEvent.self, from: Data(#"{"slot":1,"start":true}"#.utf8))
        XCTAssertNil(start.model)                                      // blind: the bridge never names the model
        let done = try d.decode(CompareEvent.self, from: Data(#"{"slot":0,"done":true,"seconds":1.5,"first_token_s":0.2,"chars":42}"#.utf8))
        XCTAssertEqual(done.firstTokenS, 0.2); XCTAssertEqual(done.chars, 42)
    }

    func testVoteAndScoreboardDecode() throws {
        let v = try decoder().decode(VoteResult.self, from: Data(#"{"winner": "a|m1", "revealed": ["a|m1", "b|m2"]}"#.utf8))
        XCTAssertEqual(v.revealed.count, 2)
        let s = try decoder().decode(ScoreList.self, from: Data(#"{"models": [{"model": "a|m1", "wins": 1, "losses": 0, "ties": 0, "battles": 1, "win_rate": 1.0}]}"#.utf8))
        XCTAssertEqual(s.models.first?.winRate, 1.0)
    }

    func testGroupEventsDecode() throws {
        let d = decoder()
        let p = try d.decode(GroupEvent.self, from: Data(#"{"participants":[{"id":"p0","name":"Ada","model":"x|y"}]}"#.utf8))
        XCTAssertEqual(p.participants?.first?.name, "Ada")
        let t = try d.decode(GroupEvent.self, from: Data(#"{"speaker":"p0","done":true,"text":"hi"}"#.utf8))
        XCTAssertEqual(t.text, "hi")
        let obj = try encoded(BridgeClient.GroupBody(participants: [GroupParticipant(model: "x|y")], transcript: [GroupTurn(speaker: "user", content: "q")], mode: "round-robin", rounds: 2, conclude: true))
        XCTAssertEqual(obj["rounds"] as? Int, 2); XCTAssertEqual(obj["conclude"] as? Bool, true)
    }
}
