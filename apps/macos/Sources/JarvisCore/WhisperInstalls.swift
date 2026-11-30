import Foundation

/// GET /v1/voice/whisper-installs: every Whisper program, model, Python package and app the bridge found on this Mac
/// (voice/whisper_scan.py; read-only, nothing is run).
public struct WhisperInstalls: Codable, Sendable, Equatable {
    public struct Item: Codable, Sendable, Equatable, Identifiable {
        public var kind: String          // program | model | python | app | source
        public var name: String
        public var path: String
        public var size: Int
        public var source: String        // Homebrew | ArjunOS | whisper.cpp | Hugging Face cache | Python 3.12 | App | …
        public var inUse: Bool
        public var id: String { path }
        public var kindTitle: String {
            switch kind {
            case "program": "Program"; case "model": "Model"; case "python": "Python package"; case "app": "App"; case "source": "Install folder"
            default: kind.capitalized
            }
        }
    }
    public var items: [Item]
    public var counts: [String: Int]
    public var totalBytes: Int

    /// Groups in display order, empty ones left out.
    public var groups: [(String, [Item])] {
        ["program", "model", "python", "app", "source"].compactMap { k in
            let list = items.filter { $0.kind == k }
            return list.isEmpty ? nil : (list[0].kindTitle, list)
        }
    }
}

extension BridgeClient {
    public func whisperInstalls() async throws -> WhisperInstalls { try await get("/v1/voice/whisper-installs") }
}
