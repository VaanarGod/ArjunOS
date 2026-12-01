// SPDX-License-Identifier: Apache-2.0
// The iPhone dashboard's view of the Mac: status, connected services, voice, Tailscale, shared agents and activity.
// Bridge side: workspace/companion/server.py (/api/companion/status, /agents, /activity, /voice/*).
import Foundation

public struct CompanionService: Codable, Sendable, Equatable, Identifiable { public var id: String; public var title: String; public var on: Bool }

public struct CompanionTailscale: Codable, Sendable, Equatable {
    public var installed: Bool?
    public var running: Bool?
    public var state: String?
    public var online: Bool?
    public var ips: [String]?
    public var dnsName: String?
    public var tailnet: String?
    public var detail: String?
}

public struct CompanionStatusInfo: Codable, Sendable, Equatable {
    public struct Voice: Codable, Sendable, Equatable { public var stt: String?; public var tts: String? }
    public var name: String
    public var version: String?
    public var device: String
    public var mac: String?
    public var offline: Bool
    public var shareActivity: Bool
    public var services: [CompanionService]
    public var voice: Voice
    public var tailscale: CompanionTailscale
    public var time: Double?
}

public struct CompanionAgent: Codable, Sendable, Equatable, Identifiable, Hashable {
    public var id: String; public var name: String; public var icon: String; public var description: String; public var model: String
}
public struct CompanionAgents: Codable, Sendable, Equatable { public var shared: Bool; public var agents: [CompanionAgent] }

public struct CompanionActivity: Codable, Sendable, Equatable {
    public struct Crew: Codable, Sendable, Equatable, Identifiable { public var id: String; public var running: Bool; public var finishedAt: Double? }
    public struct TaskRow: Codable, Sendable, Equatable, Identifiable {
        public var id: String; public var agent: String; public var state: String; public var started: Double?; public var finished: Double?; public var model: String?
    }
    public struct Routine: Codable, Sendable, Equatable, Identifiable {
        public var id: String?; public var title: String?; public var kind: String?; public var enabled: Bool?; public var nextRun: Double?
    }
    public var shared: Bool
    public var crews: [Crew]
    public var tasks: [TaskRow]
    public var routines: [Routine]
    public var runningCount: Int { crews.filter(\.running).count + tasks.filter { $0.state == "running" || $0.state == "queued" }.count }
}

public struct CompanionVoiceStatus: Codable, Sendable, Equatable {
    public struct Side: Codable, Sendable, Equatable { public var active: String?; public var macReady: Bool }
    public var stt: Side
    public var tts: Side
}

public struct CompanionTranscript: Codable, Sendable, Equatable { public var text: String; public var engine: String?; public var seconds: Double? }

extension CompanionClient {
    static let snake: JSONDecoder = { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }()

    func fetch(_ r: URLRequest) async throws -> Data {
        let (data, resp): (Data, URLResponse)
        do { (data, resp) = try await session.data(for: r) } catch let e as CompanionError { throw e } catch { throw CompanionError.unreachable(error.localizedDescription) }
        try check(resp, data)
        return data
    }
    func getSnake<T: Decodable>(_ path: String, timeout: TimeInterval = 10) async throws -> T {
        try Self.snake.decode(T.self, from: try await fetch(try request(path, timeout: timeout)))
    }

    public func status() async throws -> CompanionStatusInfo { try await getSnake("/api/companion/status") }
    public func agents() async throws -> CompanionAgents { try await getSnake("/api/companion/agents") }
    public func activity() async throws -> CompanionActivity { try await getSnake("/api/companion/activity") }
    public func voiceStatus() async throws -> CompanionVoiceStatus { try await getSnake("/api/companion/voice/status") }

    /// Sends a WAV recording to the Mac's Whisper / Parakeet. The Mac deletes it right after.
    public func transcribe(wav: Data) async throws -> CompanionTranscript {
        var r = try request("/api/companion/voice/transcribe", method: "POST", timeout: 120)
        r.httpBody = wav; r.setValue("audio/wav", forHTTPHeaderField: "Content-Type")
        return try Self.snake.decode(CompanionTranscript.self, from: try await fetch(r))
    }

    /// The Mac's Piper voice reading `text` aloud, as WAV. Throws `.server` when the Mac has no Piper voice.
    public func speak(_ text: String) async throws -> Data {
        struct B: Encodable { var text: String }
        return try await fetch(try request("/api/companion/voice/speak", method: "POST", body: try JSONEncoder().encode(B(text: String(text.prefix(8000)))), timeout: 120))
    }
}
