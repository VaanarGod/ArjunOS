// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Workspace → Calendar: parsed events and recurrence rules.
final class WorkspaceCalendarTests: XCTestCase {
    func testParsedEventDecodesAndDates() throws {
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let e = try d.decode(ParsedEvent.self, from: Data(#"{"summary": "Dentist", "start": "2026-12-01T10:30", "end": "2026-12-01T11:30", "all_day": false, "location": null, "notes": null, "reminder_minutes": 30, "rrule": null, "stated_timezone": null}"#.utf8))
        XCTAssertEqual(e.reminderMinutes, 30); XCTAssertNil(e.missing)
        let utc = TimeZone(identifier: "UTC")!
        let start = try XCTUnwrap(ParsedEvent.date(e.start, allDay: false, zone: utc))
        XCTAssertEqual(start.timeIntervalSince1970, 1796121000)
        XCTAssertNotNil(ParsedEvent.date("2026-12-24", allDay: true, zone: utc))
        let m = try d.decode(ParsedEvent.self, from: Data(#"{"missing": "What time?"}"#.utf8))
        XCTAssertEqual(m.missing, "What time?")
    }

    func testRecurrence() {
        XCTAssertEqual(SimpleRecurrence.parse("FREQ=WEEKLY;BYDAY=MO,WE;INTERVAL=2"), SimpleRecurrence(frequency: .weekly, interval: 2, weekdays: [2, 4]))
        XCTAssertEqual(SimpleRecurrence.parse("RRULE:FREQ=MONTHLY;BYDAY=2TH")?.weekdays, [5])
        XCTAssertNil(SimpleRecurrence.parse("FREQ=HOURLY")); XCTAssertNil(SimpleRecurrence.parse(nil))
    }
}
