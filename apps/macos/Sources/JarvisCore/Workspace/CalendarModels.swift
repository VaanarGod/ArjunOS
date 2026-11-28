// SPDX-License-Identifier: AGPL-3.0-only
// Calendar, ported from Odysseus (src/tools/calendar.py, manage_calendar schema). Events live in the Mac Calendar app. See NOTICE.
import Foundation

/// The event the bridge read out of a sentence, in local wall-clock time. Nothing is saved until the user presses Save.
public struct ParsedEvent: Codable, Sendable, Equatable {
    public var summary: String?
    public var start: String?
    public var end: String?
    public var allDay: Bool?
    public var location: String?
    public var notes: String?
    public var reminderMinutes: Int?
    public var rrule: String?
    public var statedTimezone: String?
    public var missing: String?

    public init(summary: String? = nil, start: String? = nil, end: String? = nil, allDay: Bool? = nil) {
        self.summary = summary; self.start = start; self.end = end; self.allDay = allDay
    }

    /// "2026-12-04T13:00" or "2026-12-04" in the given zone.
    public static func date(_ s: String?, allDay: Bool, zone: TimeZone = .current) -> Date? {
        guard let s else { return nil }
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.timeZone = zone
        f.dateFormat = allDay ? "yyyy-MM-dd" : "yyyy-MM-dd'T'HH:mm"
        return f.date(from: allDay ? String(s.prefix(10)) : String(s.prefix(16)))
    }
}

/// The subset of an iCalendar RRULE that Calendar.app's recurrence rules can hold.
public struct SimpleRecurrence: Equatable, Sendable {
    public enum Frequency: String, Sendable { case daily = "DAILY", weekly = "WEEKLY", monthly = "MONTHLY", yearly = "YEARLY" }
    public var frequency: Frequency
    public var interval: Int = 1
    public var weekdays: [Int] = []           // 1 = Sunday … 7 = Saturday (EventKit numbering)
    public var count: Int?

    public static func parse(_ rrule: String?) -> SimpleRecurrence? {
        guard let rrule, !rrule.isEmpty else { return nil }
        var parts: [String: String] = [:]
        for p in rrule.uppercased().replacingOccurrences(of: "RRULE:", with: "").split(separator: ";") {
            let kv = p.split(separator: "=", maxSplits: 1).map(String.init)
            if kv.count == 2 { parts[kv[0]] = kv[1] }
        }
        guard let f = parts["FREQ"].flatMap(Frequency.init(rawValue:)) else { return nil }
        var r = SimpleRecurrence(frequency: f)
        if let i = parts["INTERVAL"].flatMap(Int.init), i > 0 { r.interval = i }
        if let c = parts["COUNT"].flatMap(Int.init), c > 0 { r.count = c }
        let days = ["SU": 1, "MO": 2, "TU": 3, "WE": 4, "TH": 5, "FR": 6, "SA": 7]
        if let by = parts["BYDAY"] {
            r.weekdays = by.split(separator: ",").compactMap { d in days[String(d.suffix(2))] }   // ordinals like 2TH keep the weekday only
        }
        return r
    }
}
