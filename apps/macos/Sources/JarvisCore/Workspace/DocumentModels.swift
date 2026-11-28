// SPDX-License-Identifier: AGPL-3.0-only
// Documents with AI edits, ported from Odysseus (routes/document, src/agent_tools/document_tools.py). See NOTICE.
import Foundation

public struct DocSummary: Codable, Sendable, Identifiable, Equatable {
    public var id: String; public var title: String; public var language: String; public var version: Int
    public var archived: Bool; public var createdAt: String; public var updatedAt: String; public var words: Int
}
public struct DocRecord: Codable, Sendable, Identifiable, Equatable {
    public var id: String; public var title: String; public var language: String; public var content: String; public var version: Int
    public var archived: Bool; public var createdAt: String; public var updatedAt: String; public var versionCount: Int
}
struct DocLibrary: Codable { var documents: [DocSummary] }
public struct DocVersionRow: Codable, Sendable, Identifiable, Equatable { public var n: Int; public var at: String; public var source: String; public var summary: String; public var chars: Int; public var id: Int { n } }
struct DocVersions: Codable { var versions: [DocVersionRow] }
public struct DocSuggestion: Codable, Sendable, Identifiable, Equatable { public var id: String; public var find: String; public var replace: String; public var reason: String }
public struct DocInvalidEdit: Codable, Sendable, Equatable { public var number: Int; public var find: String; public var hint: String? }

/// One event of an AI edit: streamed text, then a final event saying what happened.
public struct DocAIEvent: Codable, Sendable {
    public var delta: String?
    public var done: Bool?
    public var action: String?                 // edit | rewrite | suggest | failed | none
    public var applied: Int?
    public var document: DocRecord?
    public var previous: String?
    public var suggestions: [DocSuggestion]?
    public var invalid: [DocInvalidEdit]?
    public var reply: String?
    public var error: AnyErrorText?
}

/// The bridge sends errors either as a string or as {kind, message}.
public struct AnyErrorText: Codable, Sendable, Equatable {
    public var text: String
    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let s = try? c.decode(String.self) { text = s; return }
        struct E: Decodable { var message: String? }
        text = (try? c.decode(E.self).message) ?? "Something went wrong."
    }
    public func encode(to e: Encoder) throws { var c = e.singleValueContainer(); try c.encode(text) }
}
