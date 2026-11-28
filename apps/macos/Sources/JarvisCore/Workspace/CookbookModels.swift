// SPDX-License-Identifier: AGPL-3.0-only
// Model cookbook, ported from Odysseus (services/hwfit, routes/hwfit_routes.py). See NOTICE.
import Foundation

public struct CookbookSystem: Codable, Sendable, Equatable {
    public var totalRamGb: Double?
    public var availableRamGb: Double?
    public var cpuName: String?
    public var cpuCores: Int?
    public var gpuName: String?
    public var gpuVramGb: Double?
    public var gpuCores: Int?
    public var backend: String?
    public var unifiedMemory: Bool?
}

public struct CookbookScores: Codable, Sendable, Equatable { public var quality: Double; public var speed: Double; public var fit: Double; public var context: Double }

public struct CookbookModel: Codable, Sendable, Equatable, Identifiable {
    public var name: String
    public var provider: String?
    public var parameterCount: String?
    public var paramsB: Double
    public var isMoe: Bool?
    public var useCase: String
    public var fitLevel: String             // perfect | good | marginal | too_tight
    public var runMode: String
    public var quant: String
    public var context: Int
    public var requiredGb: Double
    public var speedTps: Double
    public var score: Double
    public var scores: CookbookScores
    public var contextLength: Int?
    public var license: String
    public var description: String
    public var homepage: String
    public var installed: Bool
    public var downloadId: String
    public var id: String { name }
}

public struct CookbookResult: Codable, Sendable { public var system: CookbookSystem; public var models: [CookbookModel]; public var offline: Bool; public var ollama: Bool }
