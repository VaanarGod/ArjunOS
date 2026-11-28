import Foundation

/// One saved Crew conversation: a crew run (boss + workers) or a group chat (several models talking).
/// Kept apart from the main chats, in its own folder, and listed in the Crew screen's "Crew chats".
public struct CrewRunRecord: Codable, Sendable, Identifiable, Equatable {
    public enum Kind: String, Codable, Sendable { case crew, group }
    public struct Report: Codable, Sendable, Equatable {
        public var title: String
        public var model: String
        public var state: String
        public var text: String
        public init(title: String, model: String, state: String, text: String) { self.title = title; self.model = model; self.state = state; self.text = text }
    }
    public struct Message: Codable, Sendable, Equatable {
        public var speaker: String            // "user", "summary", or a participant id
        public var name: String
        public var text: String
        public init(speaker: String, name: String, text: String) { self.speaker = speaker; self.name = name; self.text = text }
    }
    public struct Seat: Codable, Sendable, Equatable {
        public var model: String?
        public var persona: String?
        public init(model: String?, persona: String?) { self.model = model; self.persona = persona }
    }

    public var id: UUID
    public var kind: Kind
    public var title: String
    public var createdAt: Date
    public var updatedAt: Date
    // crew run
    public var task: String
    public var boss: String?
    public var workers: [String]
    public var files: [String]
    public var finalText: String
    public var contextText: String
    public var reports: [Report]
    public var activity: [String]
    public var error: String?
    public var finished: Bool
    // group chat
    public var messages: [Message]
    public var transcript: [Message]          // what the bridge needs to continue the debate (speaker + full text)
    public var seats: [Seat]
    public var groupMode: String?
    public var rounds: Int?
    public var conclude: Bool?

    public init(id: UUID = UUID(), kind: Kind, title: String, task: String = "", createdAt: Date = Date()) {
        self.id = id; self.kind = kind; self.title = title; self.task = task
        self.createdAt = createdAt; self.updatedAt = createdAt
        boss = nil; workers = []; files = []; finalText = ""; contextText = ""; reports = []; activity = []; error = nil; finished = false
        messages = []; transcript = []; seats = []; groupMode = nil; rounds = nil; conclude = nil
    }

    public var summary: CrewRunSummary {
        CrewRunSummary(id: id, kind: kind, title: title, createdAt: createdAt, updatedAt: updatedAt, failed: error != nil, finished: finished)
    }

    /// A short list title from the job or the first message: its first line, at most 60 characters.
    public static func title(for text: String, fallback: String) -> String {
        let line = text.split(whereSeparator: \.isNewline).first.map(String.init)?.trimmingCharacters(in: .whitespaces) ?? ""
        if line.isEmpty { return fallback }
        return line.count > 60 ? String(line.prefix(59)) + "…" : line
    }

    /// The largest saved context (all worker reports). Longer runs are shortened so one record never grows without limit.
    public static let maxContextChars = 1_000_000
}

public struct CrewRunSummary: Codable, Sendable, Identifiable, Equatable {
    public var id: UUID
    public var kind: CrewRunRecord.Kind
    public var title: String
    public var createdAt: Date
    public var updatedAt: Date
    public var failed: Bool
    public var finished: Bool
}

/// One JSON file per Crew conversation plus a small index, so the list loads without decoding every report.
public final class CrewHistoryStore: @unchecked Sendable {
    public let directory: URL
    private let lock = NSLock()
    private let fm = FileManager.default
    private var index: [CrewRunSummary]?
    private let encoder: JSONEncoder = { let e = JSONEncoder(); e.dateEncodingStrategy = .iso8601; e.outputFormatting = [.sortedKeys]; return e }()
    private let decoder: JSONDecoder = { let d = JSONDecoder(); d.dateDecodingStrategy = .iso8601; return d }()
    public static let limit = 300                          // oldest records beyond this are removed

    public init(directory: URL) throws {
        self.directory = directory
        try fm.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
    }

    private func url(_ id: UUID) -> URL { directory.appendingPathComponent("\(id.uuidString).json") }
    private var indexURL: URL { directory.appendingPathComponent("index.json") }

    /// Newest first.
    public func summaries() -> [CrewRunSummary] {
        lock.lock(); defer { lock.unlock() }
        return loadIndex()
    }

    public func load(_ id: UUID) -> CrewRunRecord? {
        lock.lock(); defer { lock.unlock() }
        guard let d = try? Data(contentsOf: url(id)) else { return nil }
        return try? decoder.decode(CrewRunRecord.self, from: d)
    }

    @discardableResult
    public func save(_ record: CrewRunRecord) throws -> [CrewRunSummary] {
        lock.lock(); defer { lock.unlock() }
        var r = record
        if r.contextText.count > CrewRunRecord.maxContextChars { r.contextText = String(r.contextText.prefix(CrewRunRecord.maxContextChars)) }
        try encoder.encode(r).write(to: url(r.id), options: [.atomic])
        var list = loadIndex().filter { $0.id != r.id }
        list.insert(r.summary, at: 0)
        list.sort { $0.updatedAt > $1.updatedAt }
        if list.count > Self.limit {
            for old in list[Self.limit...] { try? fm.removeItem(at: url(old.id)) }
            list = Array(list.prefix(Self.limit))
        }
        index = list
        try? encoder.encode(list).write(to: indexURL, options: [.atomic])
        return list
    }

    @discardableResult
    public func delete(_ id: UUID) -> [CrewRunSummary] {
        lock.lock(); defer { lock.unlock() }
        try? fm.removeItem(at: url(id))
        let list = loadIndex().filter { $0.id != id }
        index = list
        try? encoder.encode(list).write(to: indexURL, options: [.atomic])
        return list
    }

    /// The cached index, else index.json, else (missing or damaged) rebuilt from the record files.
    private func loadIndex() -> [CrewRunSummary] {
        if let index { return index }
        if let d = try? Data(contentsOf: indexURL), let list = try? decoder.decode([CrewRunSummary].self, from: d) { index = list; return list }
        let files = ((try? fm.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)) ?? [])
            .filter { $0.pathExtension == "json" && $0.lastPathComponent != "index.json" }
        let list = files.compactMap { (try? Data(contentsOf: $0)).flatMap { try? decoder.decode(CrewRunRecord.self, from: $0) }?.summary }
            .sorted { $0.updatedAt > $1.updatedAt }
        index = list
        return list
    }
}
