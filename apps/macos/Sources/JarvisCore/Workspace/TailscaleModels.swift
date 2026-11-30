// SPDX-License-Identifier: Apache-2.0
// Tailscale on the Mac (bridge: workspace/tailscale.py, /v1/tailscale). Fixed commands only; system-changing ones need approval.
import Foundation

public struct TailscalePeer: Codable, Sendable, Equatable, Hashable, Identifiable {
    public var name: String
    public var dnsName: String
    public var os: String
    public var online: Bool
    public var ips: [String]
    public var id: String { dnsName.isEmpty ? name : dnsName }
}

public struct TailscaleAutostart: Codable, Sendable, Equatable {
    public var ts: Double?
    public var result: String
    public var detail: String?
}

public struct TailscaleStatus: Codable, Sendable, Equatable {
    public var installed: Bool
    public var running: Bool
    public var state: String                 // connected | disconnected | needs_login | needs_approval | starting | stopped | not_installed | unknown | unsupported
    public var detail: String?
    public var autostart: Bool
    public var app: String?
    public var cli: String?
    public var backendState: String?
    public var online: Bool?
    public var ips: [String]?
    public var dnsName: String?
    public var tailnet: String?
    public var peers: [TailscalePeer]?
    public var health: [String]?
    public var lastAutostart: TailscaleAutostart?

    public var connected: Bool { state == "connected" }
    public var title: String {
        switch state {
        case "connected": "Connected"; case "disconnected": "Off"; case "needs_login": "Needs sign-in"
        case "needs_approval": "Waiting for approval"; case "starting": "Starting"; case "stopped": "Not running"
        case "not_installed": "Not installed"; case "unsupported": "Not available"; default: "Unknown"
        }
    }
}

public struct TailscaleCommand: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var title: String
    public var command: String
    public var changesSystem: Bool
    public var needsPeer: Bool
}

public struct TailscaleRunResult: Codable, Sendable, Equatable {
    public var id: String
    public var command: String
    public var exitCode: Int?
    public var output: String?
    public var ok: Bool?
    public var needsApproval: Bool?
    public var approvalId: String?
}

extension BridgeClient {
    struct TailscaleConfig: Encodable { var autostart: Bool }
    struct TailscaleRunBody: Encodable { var peer: String; var approvalId: String? }
    struct TailscaleCommands: Decodable { var commands: [TailscaleCommand] }

    public func tailscaleStatus() async throws -> TailscaleStatus { try await get("/v1/tailscale") }
    public func setTailscale(autostart: Bool) async throws -> TailscaleStatus { try await send("PUT", "/v1/tailscale", body: TailscaleConfig(autostart: autostart)) }
    public func tailscaleCommands() async throws -> [TailscaleCommand] { try await (get("/v1/tailscale/commands") as TailscaleCommands).commands }
    public func runTailscale(_ id: String, peer: String = "", approvalId: String? = nil) async throws -> TailscaleRunResult {
        try await send("POST", "/v1/tailscale/commands/\(Self.pathSafe(id))", body: TailscaleRunBody(peer: peer, approvalId: approvalId))
    }
}
