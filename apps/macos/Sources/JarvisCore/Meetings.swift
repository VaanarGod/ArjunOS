// SPDX-License-Identifier: AGPL-3.0-only
// Work → Meetings: saved calls with a local transcript and notes (bridge: jarvis_bridge/meetings).
import Foundation

public struct MeetingSegment: Codable, Sendable, Equatable, Hashable {
    public var start: Double
    public var end: Double
    public var speaker: String
    public var text: String
}

public struct Meeting: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var app: String
    public var title: String
    public var started: Double
    public var ended: Double?
    public var duration: Int?
    public var status: String                 // recording | transcribing | summarizing | done | failed
    public var error: String?
    public var model: String?
    public var segments: Int?
    public var transcript: [MeetingSegment]?  // only from GET /v1/meetings/{id}
    public var summary: String?
    public var audioDir: String?              // only from POST /v1/meetings
    public var files: [String: String]?       // "you" / "others" → WAV path to record into

    public var isWorking: Bool { status == "transcribing" || status == "summarizing" }
    public var startedDate: Date { Date(timeIntervalSince1970: started) }
    public var statusLabel: String {
        switch status {
        case "recording": "Recording…"; case "transcribing": "Writing the transcript…"; case "summarizing": "Writing notes…"
        case "failed": "Needs attention"; default: duration.map { Self.length($0) } ?? ""
        }
    }
    public static func length(_ s: Int) -> String { s >= 3600 ? "\(s / 3600) h \(s % 3600 / 60) min" : s >= 60 ? "\(s / 60) min" : "\(s) s" }
}

public struct MeetingList: Codable, Sendable { public var meetings: [Meeting] }

extension BridgeClient {
    struct MeetingStartBody: Encodable { var app: String; var title: String }
    struct MeetingModelBody: Encodable { var model: String }
    struct MeetingTitleBody: Encodable { var title: String }
    struct OkReply: Decodable { var ok: Bool }

    public func meetings() async throws -> [Meeting] { try await get("/v1/meetings", as: MeetingList.self).meetings }
    public func meeting(_ id: String) async throws -> Meeting { try await get("/v1/meetings/\(id)") }
    /// Makes the folder the app records you.wav and others.wav into.
    public func startMeeting(app: String, title: String = "") async throws -> Meeting {
        try await send("POST", "/v1/meetings", body: MeetingStartBody(app: app, title: title))
    }
    /// Recording stopped: the bridge transcribes both tracks with local Whisper, then writes notes with `model` ("endpoint|model", local only).
    public func finishMeeting(_ id: String, model: String) async throws -> Meeting {
        try await send("POST", "/v1/meetings/\(id)/finish", body: MeetingModelBody(model: model))
    }
    public func retryMeeting(_ id: String, model: String) async throws -> Meeting {
        try await send("POST", "/v1/meetings/\(id)/retry", body: MeetingModelBody(model: model))
    }
    public func renameMeeting(_ id: String, title: String) async throws -> Meeting {
        try await send("PATCH", "/v1/meetings/\(id)", body: MeetingTitleBody(title: title))
    }
    public func deleteMeeting(_ id: String) async throws { _ = try await send("DELETE", "/v1/meetings/\(id)", as: OkReply.self) }
}
