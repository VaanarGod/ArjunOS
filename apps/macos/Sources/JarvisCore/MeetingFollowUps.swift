// SPDX-License-Identifier: AGPL-3.0-only
// Work → Meetings → Follow-ups: a meeting's action items as draft to-dos (bridge: jarvis_bridge/meetings/followups.py).
// The app saves the ones the user approves into Reminders, then tells the bridge which, so they aren't offered twice.
import Foundation

public struct MeetingFollowUp: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var title: String
    public var owner: String
    public var mine: Bool
    public var due: String?          // YYYY-MM-DD, local day
    public var dueText: String?      // the words the notes used ("Friday")
    public var saved: Bool

    public var dueDate: Date? {
        guard let due else { return nil }
        let f = DateFormatter(); f.calendar = Calendar(identifier: .gregorian); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy-MM-dd"
        return f.date(from: due)
    }
}

public struct MeetingFollowUps: Codable, Sendable, Equatable {
    public var id: String
    public var title: String
    public var items: [MeetingFollowUp]
    public var savedCount: Int
}

extension BridgeClient {
    public struct SavedFollowUp: Encodable, Sendable {
        public var id: String; public var title: String; public var due: String?
        public init(id: String, title: String, due: String?) { self.id = id; self.title = title; self.due = due }
    }
    struct SavedFollowUpsBody: Encodable { var items: [SavedFollowUp] }

    public func meetingFollowUps(_ id: String) async throws -> MeetingFollowUps { try await get("/v1/meetings/\(id)/followups") }
    /// Call after the approved to-dos were added to Reminders.
    public func markFollowUpsSaved(_ id: String, _ items: [SavedFollowUp]) async throws -> MeetingFollowUps {
        try await send("POST", "/v1/meetings/\(id)/followups/saved", body: SavedFollowUpsBody(items: items))
    }
}
