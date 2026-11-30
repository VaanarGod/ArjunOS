// SPDX-License-Identifier: AGPL-3.0-only
// Remote access for paired phones, ported from Odysseus (companion/pairing.py, companion/routes.py). See NOTICE.
import Foundation

public struct CompanionAddress: Codable, Sendable, Equatable, Hashable { public var host: String; public var tailscale: Bool; public var url: String }

public struct CompanionDevice: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var name: String
    public var prefix: String
    public var created: Double
    public var lastUsed: Double?
}

public struct CompanionStatus: Codable, Sendable, Equatable {
    public var enabled: Bool
    public var running: Bool
    public var port: Int
    public var error: String?
    public var addresses: [CompanionAddress]
    public var devices: [CompanionDevice]
    public var shareActivity: Bool?          // paired phones may see agents and activity (off by default)
}

/// Shown once: the token itself is never stored on the Mac, only its hash.
public struct CompanionPairing: Codable, Sendable, Equatable {
    public var device: CompanionDevice
    public var token: String
    public var host: String
    public var port: Int
    public var url: String
}
