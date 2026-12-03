// SPDX-License-Identifier: Apache-2.0
// Chat history and appearance shared between the Mac app and a paired iPhone (bridge: workspace/companion/chatsync.py).
import Foundation

/// One saved chat as the Mac lists it for the phone (no messages).
public struct SyncedChatHeader: Codable, Sendable, Equatable {
    public var id: String
    public var title: String
    public var updatedAt: String
}

/// The look both apps share: the design (classic | dark) and the black tint (black | midnight | ember | forest | plum).
public struct SharedAppearance: Codable, Sendable, Equatable {
    public var design: String
    public var tint: String
    public var updated: Double
    public var source: String?
    public init(design: String, tint: String, updated: Double, source: String? = nil) {
        self.design = design; self.tint = tint; self.updated = updated; self.source = source
    }
}

/// Decides what one sync does. Dates are compared to the second (the JSON files keep whole seconds).
/// `known`: chats seen on both sides at the last sync, with the time they had then. A chat the phone knew that the Mac no
/// longer lists, and that hasn't changed on the phone since, was deleted on the Mac, so the phone deletes it too.
public enum ChatSyncPlan {
    public struct Actions: Equatable, Sendable {
        public var download: [UUID] = []
        public var upload: [UUID] = []
        public var deleteLocal: [UUID] = []
        public var deleteRemote: [UUID] = []
        public init() {}
    }

    public static func seconds(_ d: Date) -> Int { Int(d.timeIntervalSince1970.rounded(.down)) }

    public static func plan(local: [UUID: Date], remote: [UUID: Date], known: [UUID: Date], deletedHere: Set<UUID>) -> Actions {
        var a = Actions()
        for (id, r) in remote {
            if deletedHere.contains(id) { a.deleteRemote.append(id); continue }
            guard let l = local[id] else { a.download.append(id); continue }
            if seconds(r) > seconds(l) { a.download.append(id) } else if seconds(l) > seconds(r) { a.upload.append(id) }
        }
        for (id, l) in local where remote[id] == nil {
            if let k = known[id], seconds(l) <= seconds(k) { a.deleteLocal.append(id) } else { a.upload.append(id) }
        }
        a.download.sort { $0.uuidString < $1.uuidString }; a.upload.sort { $0.uuidString < $1.uuidString }
        a.deleteLocal.sort { $0.uuidString < $1.uuidString }; a.deleteRemote.sort { $0.uuidString < $1.uuidString }
        return a
    }

    /// The bridge's `updatedAt` strings ("2026-12-02T10:00:00Z").
    public static func date(_ s: String) -> Date? {
        let f = ISO8601DateFormatter()
        if let d = f.date(from: s) { return d }
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.date(from: s)
    }

    /// The same encoding the Mac's ConversationStore writes, so files from either side read the same.
    public static let encoder: JSONEncoder = { let e = JSONEncoder(); e.dateEncodingStrategy = .iso8601; e.outputFormatting = [.sortedKeys]; return e }()
    public static let decoder: JSONDecoder = { let d = JSONDecoder(); d.dateDecodingStrategy = .iso8601; return d }()
}

extension CompanionClient {
    struct ChatList: Decodable { var chats: [SyncedChatHeader] }
    struct AppearanceBox: Codable { var appearance: SharedAppearance? }

    func send(_ method: String, _ path: String, body: Data?, timeout: TimeInterval = 60) async throws -> (Data, HTTPURLResponse) {
        let (data, resp): (Data, URLResponse)
        do { (data, resp) = try await session.data(for: try request(path, method: method, body: body, timeout: timeout)) }
        catch let e as CompanionError { throw e } catch { throw CompanionError.unreachable(error.localizedDescription) }
        guard let http = resp as? HTTPURLResponse else { throw CompanionError.unreachable("no answer") }
        if http.statusCode == 401 { throw CompanionError.unauthorized }
        return (data, http)
    }

    public func chatList() async throws -> [SyncedChatHeader] { try await get("/api/companion/chats", as: ChatList.self).chats }

    public func fetchChat(_ id: UUID) async throws -> Conversation {
        let (data, http) = try await send("GET", "/api/companion/chats/\(id.uuidString)", body: nil)
        try check(http, data)
        return try ChatSyncPlan.decoder.decode(Conversation.self, from: data)
    }

    /// false when the Mac has a newer copy (the next sync downloads it).
    @discardableResult
    public func uploadChat(_ c: Conversation) async throws -> Bool {
        let (data, http) = try await send("PUT", "/api/companion/chats/\(c.id.uuidString)", body: try ChatSyncPlan.encoder.encode(c), timeout: 120)
        if http.statusCode == 409 { return false }
        try check(http, data)
        return true
    }

    public func deleteChat(_ id: UUID) async throws {
        let (data, http) = try await send("DELETE", "/api/companion/chats/\(id.uuidString)", body: nil)
        try check(http, data)
    }

    public func appearance() async throws -> SharedAppearance? { try await get("/api/companion/appearance", as: AppearanceBox.self).appearance }

    @discardableResult
    public func setAppearance(_ a: SharedAppearance) async throws -> SharedAppearance? {
        let (data, http) = try await send("PUT", "/api/companion/appearance", body: try JSONEncoder().encode(a))
        try check(http, data)
        return try JSONDecoder().decode(AppearanceBox.self, from: data).appearance
    }
}
