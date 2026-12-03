import EventKit
import JarvisCore

/// Reads today's events and the reminders due by tonight from the same EventKit store as Work → Calendar, for the morning brief.
/// Never asks for access: it only reads what the Calendar screen was already allowed to see.
enum AgendaFeed {
    private static let store = EKEventStore()

    static func today(now: Date = Date()) async -> AgendaSnapshot {
        let cal = Calendar.current, start = cal.startOfDay(for: now), end = cal.date(byAdding: .day, value: 1, to: start)!
        let iso = DateFormatter(); iso.dateFormat = "yyyy-MM-dd'T'HH:mm"
        let day = DateFormatter(); day.dateFormat = "yyyy-MM-dd"
        var events: [AgendaEvent]?
        store.refreshSourcesIfNecessary()          // accounts added since launch (e.g. a school Exchange account)
        if EKEventStore.authorizationStatus(for: .event) == .fullAccess {
            events = store.events(matching: store.predicateForEvents(withStart: start, end: end, calendars: nil))
                .sorted { $0.startDate < $1.startDate }.prefix(30)
                .map { AgendaEvent(title: $0.title ?? "", start: iso.string(from: $0.startDate), end: iso.string(from: $0.endDate),
                                   allDay: $0.isAllDay, location: $0.location ?? "", calendar: $0.calendar?.title ?? "") }
        }
        var reminders: [AgendaReminder]?
        if EKEventStore.authorizationStatus(for: .reminder) == .fullAccess {
            let pred = store.predicateForIncompleteReminders(withDueDateStarting: nil, ending: end, calendars: nil)
            let rs: [EKReminder] = await withCheckedContinuation { c in store.fetchReminders(matching: pred) { c.resume(returning: $0 ?? []) } }
            reminders = rs.compactMap { r in
                guard let due = r.dueDateComponents.flatMap({ cal.date(from: $0) }), due < end else { return nil }
                return AgendaReminder(title: r.title ?? "", due: iso.string(from: due), list: r.calendar?.title ?? "")
            }.sorted { ($0.due ?? "") < ($1.due ?? "") }.prefix(30).map { $0 }
        }
        return AgendaSnapshot(day: day.string(from: now), events: events, reminders: reminders)
    }
}
