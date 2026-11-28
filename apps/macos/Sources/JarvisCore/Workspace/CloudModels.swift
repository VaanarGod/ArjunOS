// SPDX-License-Identifier: AGPL-3.0-only
// Workspace features ported from Odysseus (github.com/odysseus-dev/odysseus, AGPL-3.0). See NOTICE.
import Foundation

/// Hosted model providers the user can connect with their own API key (Settings → Cloud models).
public struct CloudStatus: Codable, Sendable, Equatable {
    public var offlineMode: Bool
    public var sharePersonalContext: Bool
    public var providers: [CloudProvider]
}

public struct CloudProvider: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var label: String
    public var baseUrl: String
    public var kind: String
    public var keyUrl: String
    public var keyPrefix: String
    public var connected: Bool
    public var enabled: Bool

    public init(id: String, label: String, baseUrl: String, kind: String,
                keyUrl: String, keyPrefix: String, connected: Bool, enabled: Bool) {
        self.id = id; self.label = label; self.baseUrl = baseUrl; self.kind = kind
        self.keyUrl = keyUrl; self.keyPrefix = keyPrefix; self.connected = connected; self.enabled = enabled
    }
}

public struct CloudTest: Codable, Sendable, Equatable {
    public var ok: Bool
    public var models: Int?
    public var error: APIErrorPayload?
}

public struct CloudConnectResult: Codable, Sendable, Equatable {
    public var id: String
    public var endpoint: String
    public var label: String
    public var test: CloudTest
}

public enum CloudEndpoint {
    public static let prefix = "cloud:"
    public static func isCloud(_ endpoint: String) -> Bool { endpoint.hasPrefix(prefix) }
    /// "cloud:openai" -> "openai"
    public static func providerID(_ endpoint: String) -> String? { isCloud(endpoint) ? String(endpoint.dropFirst(prefix.count)) : nil }
}
