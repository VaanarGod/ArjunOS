// Round 32: a plan with saved-agent roles and workers that wait for others, and the "quick answers" switch (same JSON the bridge sends and reads).
import XCTest
@testable import JarvisCore

final class CrewTeamTests: XCTestCase {
    func testPlanWithRolesAndWaitsDecodes() throws {
        let line = #"{"plan": {"subtasks": [{"id": "w1", "title": "Find facts", "inputs": [], "model": "ol|a:1b", "instructions": "x", "size": "small", "role": "Researcher", "after": null}, {"id": "w2", "title": "Write", "inputs": [], "model": "ol|a:1b", "instructions": "y", "size": "small", "role": null, "after": ["w1"]}], "conventions": []}}"#
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let ev = try d.decode(CrewEvent.self, from: Data(line.utf8))
        let subs = try XCTUnwrap(ev.plan?.subtasks)
        XCTAssertEqual(subs[0].role, "Researcher"); XCTAssertNil(subs[0].after)
        XCTAssertNil(subs[1].role); XCTAssertEqual(subs[1].after, ["w1"])
    }
    func testQuickSwitchIsSent() throws {
        let on = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(CrewRequest(task: "t", boss: "b"))) as? [String: Any])
        XCTAssertEqual(on["quick"] as? Bool, true)
        let off = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(CrewRequest(task: "t", boss: "b", quick: false))) as? [String: Any])
        XCTAssertEqual(off["quick"] as? Bool, false)
    }
}
