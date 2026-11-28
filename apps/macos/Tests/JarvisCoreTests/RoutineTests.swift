import XCTest
@testable import JarvisCore

final class RoutineTests: XCTestCase {
    private var decoder: JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testScheduleSummaries() {
        XCTAssertEqual(RoutineSchedule(type: "daily", at: "08:00").summary, "Every day at 08:00")
        XCTAssertEqual(RoutineSchedule(type: "weekdays", at: "07:15").summary, "Weekdays at 07:15")
        XCTAssertEqual(RoutineSchedule(type: "weekly", at: "09:00", days: [4, 0]).summary, "Mon, Fri at 09:00")
        XCTAssertEqual(RoutineSchedule(type: "interval", everyMinutes: 120).summary, "Every 2 hours")
        XCTAssertEqual(RoutineSchedule(type: "interval", everyMinutes: 60).summary, "Every 1 hour")
        XCTAssertEqual(RoutineSchedule(type: "interval", everyMinutes: 45).summary, "Every 45 minutes")
        XCTAssertEqual(RoutineSchedule(type: "once", at: "10:00", date: "2026-12-01").summary, "On 2026-12-01 at 10:00")
    }

    func testDraftChecksMatchTheBridgeRules() {
        XCTAssertEqual(RoutineDraft(title: " ").problems, ["Give it a title."])
        XCTAssertTrue(RoutineDraft(title: "x", schedule: RoutineSchedule(at: "9am")).problems.contains("The time must look like 08:30."))
        XCTAssertTrue(RoutineDraft(title: "x", schedule: RoutineSchedule(type: "weekly")).problems.contains("Choose at least one day."))
        XCTAssertTrue(RoutineDraft(title: "x", schedule: RoutineSchedule(type: "once")).problems.contains("Choose a date."))
        XCTAssertTrue(RoutineDraft(title: "x", schedule: RoutineSchedule(type: "interval", everyMinutes: 2)).problems.count == 1)
        XCTAssertEqual(RoutineDraft(title: "Stretch", schedule: RoutineSchedule(type: "interval", everyMinutes: 30)).problems, [])
    }

    func testWireFormat() throws {
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase; e.outputFormatting = .sortedKeys
        let json = String(data: try e.encode(RoutineDraft(kind: "brief", title: "Daily brief", schedule: RoutineSchedule(type: "interval", everyMinutes: 30), acOnly: true)), encoding: .utf8)!
        XCTAssertTrue(json.contains(#""every_minutes":30"#)); XCTAssertTrue(json.contains(#""ac_only":true"#)); XCTAssertTrue(json.contains(#""min_free_mb":2000"#))
        let list = try decoder.decode(RoutineList.self, from: Data(#"""
        {"routines":[{"id":"rt_1","kind":"brief","title":"Daily brief","message":"","schedule":{"type":"daily","at":"07:30","date":"","days":[],"every_minutes":60},
          "enabled":true,"ac_only":false,"min_free_mb":2000,"model":"","created":1,"last_run":5,"last_outcome":"low_memory","next_run":10}],"paused":false,"last_tick":null}
        """#.utf8))
        XCTAssertEqual(list.routines[0].outcomeText, "Skipped: not enough free memory"); XCTAssertEqual(list.routines[0].nextRun, 10)
        XCTAssertEqual(RoutineDraft(list.routines[0]).schedule.at, "07:30")
        let n = try decoder.decode(RoutineNotificationList.self, from: Data(#"{"notifications":[{"id":"nt_1","routine_id":null,"title":"t","body":"b","created":1,"delivered":false,"kind":"reminder"}]}"#.utf8))
        XCTAssertNil(n.notifications[0].routineId)
    }
}
