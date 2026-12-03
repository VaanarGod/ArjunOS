import Foundation

/// Today's calendar and reminders as the app reads them from the Calendar screen's EventKit store, handed to the bridge
/// (PUT /v1/routines/agenda) so the morning brief uses the same data you see under Work → Calendar.
public struct AgendaSnapshot: Codable, Sendable, Equatable {
    public var day: String                       // yyyy-MM-dd, local
    public var events: [AgendaEvent]?            // nil = no Calendar access
    public var reminders: [AgendaReminder]?      // nil = no Reminders access
    public init(day: String, events: [AgendaEvent]?, reminders: [AgendaReminder]?) { self.day = day; self.events = events; self.reminders = reminders }
}
public struct AgendaEvent: Codable, Sendable, Equatable {
    public var title: String; public var start: String; public var end: String; public var allDay: Bool; public var location: String; public var calendar: String
    public init(title: String, start: String, end: String, allDay: Bool, location: String = "", calendar: String = "") {
        self.title = title; self.start = start; self.end = end; self.allDay = allDay; self.location = location; self.calendar = calendar
    }
}
public struct AgendaReminder: Codable, Sendable, Equatable {
    public var title: String; public var due: String?; public var list: String
    public init(title: String, due: String?, list: String = "") { self.title = title; self.due = due; self.list = list }
}
struct AgendaAck: Codable, Sendable { var ok: Bool }

extension BridgeClient {
    public func putAgenda(_ a: AgendaSnapshot) async throws { let _: AgendaAck = try await send("PUT", "/v1/routines/agenda", body: a) }
}
