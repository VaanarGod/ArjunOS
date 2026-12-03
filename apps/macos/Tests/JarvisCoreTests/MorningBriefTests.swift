import XCTest
@testable import JarvisCore

final class MorningBriefTests: XCTestCase {
    func testMorningDraftDefaultsAndRoundTrip() throws {
        let d = RoutineDraft.morning()
        XCTAssertEqual(d.kind, "morning"); XCTAssertEqual(d.deliver, ["email"]); XCTAssertEqual(d.schedule.type, "weekdays")
        XCTAssertTrue(d.problems.isEmpty)
        var none = d; none.sections = []
        XCTAssertTrue(none.problems.contains("Choose at least one thing to include."))
        let enc = JSONEncoder(); enc.keyEncodingStrategy = .convertToSnakeCase
        let json = try XCTUnwrap(String(data: enc.encode(d), encoding: .utf8))
        XCTAssertTrue(json.contains("\"deliver\":[\"email\"]") && json.contains("\"sections\""))
    }

    func testItemWithAndWithoutNewFieldsDecodes() throws {
        let dec = JSONDecoder(); dec.keyDecodingStrategy = .convertFromSnakeCase
        let base = #""id":"r1","kind":"morning","title":"Morning brief","message":"","schedule":{"type":"weekdays","at":"07:00","date":"","days":[],"every_minutes":60},"enabled":true,"ac_only":false,"min_free_mb":2000,"model":"","created":1,"last_run":null,"last_outcome":"","next_run":null"#
        let new = try dec.decode(RoutineItem.self, from: Data(("{" + base + #","deliver":["email"],"place":"Cary","sections":["calendar"]}"#).utf8))
        XCTAssertEqual(RoutineDraft(new).place, "Cary"); XCTAssertEqual(RoutineDraft(new).deliver, ["email"])   // editing keeps delivery
        XCTAssertNil(try dec.decode(RoutineItem.self, from: Data(("{" + base + "}").utf8)).deliver)
    }

    func testAgendaEncodesForTheBridge() throws {
        let enc = JSONEncoder(); enc.keyEncodingStrategy = .convertToSnakeCase; enc.outputFormatting = .sortedKeys
        let a = AgendaSnapshot(day: "2026-12-02", events: [AgendaEvent(title: "Standup", start: "2026-12-02T09:30", end: "2026-12-02T09:45", allDay: false)], reminders: nil)
        let json = try XCTUnwrap(String(data: enc.encode(a), encoding: .utf8))
        XCTAssertTrue(json.contains("\"all_day\":false") && json.contains("\"day\":\"2026-12-02\""))
        XCTAssertFalse(json.contains("reminders"))          // nil = no Reminders access; the bridge then says so
    }
}
