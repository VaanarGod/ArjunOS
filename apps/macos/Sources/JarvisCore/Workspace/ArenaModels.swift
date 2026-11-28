// SPDX-License-Identifier: AGPL-3.0-only
// Workspace features ported from Odysseus (github.com/odysseus-dev/odysseus, AGPL-3.0). See NOTICE.
import Foundation

// MARK: Personas (Odysseus presets + character templates)
public struct PersonaRecord: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var name: String
    public var characterName: String
    public var systemPrompt: String
    public var temperature: Double
    public var maxTokens: Int
    public var builtin: Bool
    public var personaMemory: String
    public var personaMemorySchema: String
}

public struct GroupPreset: Codable, Sendable, Equatable, Identifiable {
    public var name: String
    public var participants: [GroupParticipant]
    public var mode: String?
    public var rounds: Int?
    public var id: String { name }
    public init(name: String, participants: [GroupParticipant], mode: String?, rounds: Int?) {
        self.name = name; self.participants = participants; self.mode = mode; self.rounds = rounds
    }
}

public struct GroupParticipant: Codable, Sendable, Equatable, Hashable {
    public var model: String                 // "endpoint|model"
    public var persona: String?
    public var name: String?
    public init(model: String, persona: String? = nil, name: String? = nil) { self.model = model; self.persona = persona; self.name = name }
}

public struct PersonaList: Codable, Sendable { public var active: String?; public var personas: [PersonaRecord]; public var groups: [GroupPreset] }

// MARK: Group chat / debate
public struct GroupTurn: Codable, Sendable, Equatable {
    public var speaker: String               // "user" or a participant id ("p0"…)
    public var content: String
    public init(speaker: String, content: String) { self.speaker = speaker; self.content = content }
}

public struct GroupSpeaker: Codable, Sendable, Equatable { public var id: String; public var name: String; public var model: String }

public struct GroupEvent: Codable, Sendable {
    public var participants: [GroupSpeaker]?
    public var speaker: String?
    public var name: String?
    public var start: Bool?
    public var delta: String?
    public var thinking: Bool?
    public var done: Bool?
    public var text: String?
    public var round: Int?
    public var error: APIErrorPayload?
}

// MARK: Compare
public struct CompareEvent: Codable, Sendable {
    public var id: String?
    public var slots: Int?
    public var blind: Bool?
    public var slot: Int?
    public var start: Bool?
    public var model: String?
    public var delta: String?
    public var thinking: Bool?
    public var done: Bool?
    public var seconds: Double?
    public var firstTokenS: Double?
    public var chars: Int?
    public var error: APIErrorPayload?
}

public struct VoteResult: Codable, Sendable, Equatable { public var winner: String; public var revealed: [String] }

public struct ScoreRow: Codable, Sendable, Equatable, Identifiable {
    public var model: String
    public var wins: Int
    public var losses: Int
    public var ties: Int
    public var battles: Int
    public var winRate: Double
    public var id: String { model }
}
struct ScoreList: Codable { var models: [ScoreRow] }

public struct DeltaEvent: Codable, Sendable { public var delta: String?; public var done: Bool?; public var error: APIErrorPayload? }
