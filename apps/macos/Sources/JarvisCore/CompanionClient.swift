// SPDX-License-Identifier: Apache-2.0
// The phone side of Remote access: talks to the Mac's companion server (workspace/companion, /api/companion/...) with the
// chat-scoped token from the pairing QR. Used by the iPhone app in apps/ios; builds on macOS too (and is unit-tested there).
import Foundation

/// What the pairing QR on the Mac contains: either `http://host:port/#t=TOKEN` or the JSON `{"v":1,"host":..,"port":..,"token":..}`.
public struct CompanionPairingInfo: Codable, Sendable, Equatable {
    public var host: String
    public var port: Int
    public var token: String
    public init(host: String, port: Int, token: String) { self.host = host; self.port = port; self.token = token }

    public var baseURL: URL? { URL(string: "http://\(host.contains(":") ? "[\(host)]" : host):\(port)") }

    /// Parses a scanned or pasted pairing code. Only private-network hosts are accepted (LAN, Tailscale, localhost).
    public static func parse(_ raw: String) -> CompanionPairingInfo? {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.hasPrefix("{"), let d = text.data(using: .utf8),
           let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
           let host = j["host"] as? String, let port = (j["port"] as? Int) ?? Int("\(j["port"] ?? "")"), let token = j["token"] as? String {
            return validated(CompanionPairingInfo(host: host, port: port, token: token))
        }
        guard let u = URLComponents(string: text), let host = u.host, let port = u.port, let frag = u.fragment else { return nil }
        let token = frag.split(separator: "&").first { $0.hasPrefix("t=") }.map { String($0.dropFirst(2)) }
        guard let token, !token.isEmpty else { return nil }
        return validated(CompanionPairingInfo(host: host, port: port, token: token))
    }

    static func validated(_ p: CompanionPairingInfo) -> CompanionPairingInfo? {
        guard (1...65535).contains(p.port), p.token.count >= 16, isPrivateHost(p.host) else { return nil }
        return p
    }

    /// 10/8, 172.16/12, 192.168/16, 100.64/10 (Tailscale), 127/8, *.local, *.ts.net and fd7a:115c:a1e0::/48 (Tailscale IPv6).
    public static func isPrivateHost(_ h: String) -> Bool {
        let host = h.lowercased()
        if host == "localhost" || host.hasSuffix(".local") || host.hasSuffix(".ts.net") { return true }
        if host.hasPrefix("fd7a:115c:a1e0:") || host == "::1" { return true }
        let parts = host.split(separator: ".").compactMap { Int($0) }
        guard parts.count == 4, parts.allSatisfy({ (0...255).contains($0) }) else { return false }
        switch (parts[0], parts[1]) {
        case (10, _), (127, _), (192, 168): return true
        case (172, 16...31): return true
        case (100, 64...127): return true
        default: return false
        }
    }
}

public struct CompanionModel: Codable, Sendable, Equatable, Identifiable, Hashable {
    public var ref: String; public var id: String; public var endpoint: String; public var local: Bool
}

public struct CompanionPing: Codable, Sendable {
    public var ok: Bool; public var name: String; public var device: String
    public var addresses: [String]?                 // every address the Mac answers on (Wi-Fi, name.local, Tailscale); older Macs omit it
}

/// Which of the Mac's addresses to try, in order. On Wi-Fi the home network comes first (fast, no VPN needed), then the
/// Mac's .local name, then Tailscale; away from Wi-Fi, Tailscale first. Only private-network addresses are ever used.
public enum CompanionRoutes {
    public static func isTailscale(_ h: String) -> Bool {
        let host = h.lowercased()
        if host.hasSuffix(".ts.net") || host.hasPrefix("fd7a:115c:a1e0:") { return true }
        let p = host.split(separator: ".").compactMap { Int($0) }
        return p.count == 4 && p[0] == 100 && (64...127).contains(p[1])
    }
    public static func order(paired: String, known: [String], onWiFi: Bool) -> [String] {
        var all: [String] = []
        for h in [paired] + known where CompanionPairingInfo.isPrivateHost(h) && !all.contains(h) && h != "localhost" && !h.hasPrefix("127.") { all.append(h) }
        let ts = all.filter(isTailscale)
        let local = all.filter { !isTailscale($0) && $0.hasSuffix(".local") }
        let lan = all.filter { !isTailscale($0) && !$0.hasSuffix(".local") }
        return onWiFi ? lan + local + ts : ts + lan + local
    }
}

public enum CompanionError: Error, LocalizedError, Equatable {
    case notPaired, unauthorized, unreachable(String), server(String)
    public var errorDescription: String? {
        switch self {
        case .notPaired: "Pair with your Mac first: on the Mac, Settings → Remote access → Pair a phone."
        case .unauthorized: "The Mac no longer accepts this phone. Pair it again."
        case .unreachable(let m): "Can't reach your Mac (\(m)). Is ArjunOS open, Remote access on, and this phone on the same Wi-Fi or Tailscale?"
        case .server(let m): m
        }
    }
}

/// Client for the Mac's companion API. Stateless apart from the pairing; safe to share.
public struct CompanionClient: Sendable {
    public let pairing: CompanionPairingInfo
    let session: URLSession
    public init(pairing: CompanionPairingInfo, session: URLSession = .shared) { self.pairing = pairing; self.session = session }

    func request(_ path: String, method: String = "GET", body: Data? = nil, timeout: TimeInterval = 15) throws -> URLRequest {
        guard let base = pairing.baseURL, let url = URL(string: path, relativeTo: base) else { throw CompanionError.notPaired }
        var r = URLRequest(url: url, timeoutInterval: timeout)
        r.httpMethod = method
        r.setValue("Bearer \(pairing.token)", forHTTPHeaderField: "Authorization")
        if let body { r.httpBody = body; r.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        return r
    }

    func check(_ resp: URLResponse, _ data: Data) throws {
        guard let http = resp as? HTTPURLResponse else { throw CompanionError.unreachable("no answer") }
        if http.statusCode == 401 { throw CompanionError.unauthorized }
        guard (200..<300).contains(http.statusCode) else {
            let msg = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]).flatMap { ($0["detail"] ?? $0["error"]) as? String }
            throw CompanionError.server(msg ?? "The Mac answered \(http.statusCode).")
        }
    }

    func get<T: Decodable>(_ path: String, as: T.Type, timeout: TimeInterval = 15) async throws -> T {
        let (data, resp): (Data, URLResponse)
        do { (data, resp) = try await session.data(for: try request(path, timeout: timeout)) } catch let e as CompanionError { throw e } catch { throw CompanionError.unreachable(error.localizedDescription) }
        try check(resp, data)
        return try JSONDecoder().decode(T.self, from: data)
    }

    public func ping(timeout: TimeInterval = 15) async throws -> CompanionPing { try await get("/api/companion/ping", as: CompanionPing.self, timeout: timeout) }

    struct ModelList: Decodable { var models: [CompanionModel] }
    public func models() async throws -> [CompanionModel] { try await get("/api/companion/models", as: ModelList.self).models }

    struct ChatBody: Encodable {
        struct M: Encodable { var role: String; var content: String; var images: [String]?; var imageText: String?; enum CodingKeys: String, CodingKey { case role, content, images, imageText = "image_text" } }
        var model: String; var messages: [M]; var agent: String?; var voice: Bool?
    }
    public enum ChatEvent: Sendable, Equatable { case delta(String), done, error(String) }
    /// Photos per message the Mac accepts (each a JPEG, base64).
    public static let maxImages = 4

    /// Streams one answer. `messages` are the conversation so far (user / assistant), oldest first.
    /// `agent` (optional) is one of the Mac's agents shared with the phone: its instructions are used, never its tools.
    /// `voice`: the answer will be spoken, so the Mac asks for a short, spoken-style reply without hidden reasoning first.
    public func chat(model: String, messages: [ChatMessage], agent: String? = nil, voice: Bool = false) -> AsyncThrowingStream<ChatEvent, Error> {
        let kept = Array(messages.filter { $0.role == "user" || $0.role == "assistant" }.suffix(40))
        let body = ChatBody(model: model, messages: kept.enumerated().map { i, m in
            // photos go with the user's message; only those in the last few turns are sent again (follow-up questions about them still work)
            let photos = m.role == "user" && i >= kept.count - 4 ? Array((m.attachments ?? []).filter { $0.kind == "image" && $0.imageBase64 != nil }.prefix(Self.maxImages)) : []
            // the text read from each photo on the phone goes too, for a model that can't see pictures
            let seen = photos.compactMap { $0.text?.isEmpty == false ? $0.text : nil }.joined(separator: "\n\n")
            return .init(role: m.role, content: m.content, images: photos.isEmpty ? nil : photos.compactMap(\.imageBase64),
                         imageText: seen.isEmpty ? nil : String(seen.prefix(20_000)))
        }, agent: agent, voice: voice ? true : nil)
        let session = self.session
        let req: URLRequest? = try? request("/api/companion/chat", method: "POST", body: try? JSONEncoder().encode(body), timeout: 600)
        return AsyncThrowingStream { continuation in
            let task = Task {
                guard let req else { continuation.finish(throwing: CompanionError.notPaired); return }
                do {
                    let (bytes, resp) = try await session.bytes(for: req)
                    if let http = resp as? HTTPURLResponse, http.statusCode == 401 { throw CompanionError.unauthorized }
                    if let http = resp as? HTTPURLResponse, !(200..<300).contains(http.statusCode) { throw CompanionError.server("The Mac answered \(http.statusCode).") }
                    for try await line in bytes.lines {
                        guard let payload = SSE.dataPayload(line), let d = payload.data(using: .utf8),
                              let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { continue }
                        if let t = j["delta"] as? String { continuation.yield(.delta(t)) }
                        if let e = j["error"] { continuation.yield(.error("\(e)")) }
                        if j["done"] as? Bool == true { continuation.yield(.done) }
                    }
                    continuation.finish()
                } catch is CancellationError { continuation.finish() }
                catch let e as CompanionError { continuation.finish(throwing: e) }
                catch { continuation.finish(throwing: CompanionError.unreachable(error.localizedDescription)) }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}
