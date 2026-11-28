// SPDX-License-Identifier: AGPL-3.0-only
// Deep research, ported from Odysseus (src/deep_research.py, services/research). See NOTICE.
import Foundation

/// What the research loop is doing right now (Odysseus progress events: planning, searching, reading, analyzing, writing, error).
public struct ResearchProgress: Codable, Sendable, Equatable {
    public var phase: String?
    public var round: Int?
    public var url: String?
    public var title: String?
    public var message: String?
    public var queryPreview: String?
    public var totalSources: Int?
    public var totalFindings: Int?
}

public struct ResearchSource: Codable, Sendable, Equatable, Hashable { public var url: String; public var title: String }

public struct ResearchFinding: Codable, Sendable, Equatable { public var url: String?; public var title: String?; public var summary: String?; public var evidence: String? }

public struct ResearchReport: Codable, Sendable, Identifiable {
    public var id: String
    public var query: String
    public var model: String?
    public var status: String               // running | done | error | cancelled
    public var progress: ResearchProgress?
    public var report: String?
    public var error: String?
    public var startedAt: Double?
    public var completedAt: Double?
    public var parent: String?
    public var sources: [ResearchSource]?
    public var findings: [ResearchFinding]?
    public var isRunning: Bool { status == "running" }
}

public struct ResearchRow: Codable, Sendable, Identifiable, Equatable {
    public var id: String
    public var query: String
    public var status: String
    public var model: String?
    public var startedAt: Double?
    public var completedAt: Double?
    public var parent: String?
    public var sources: Int
}
struct ResearchLibrary: Codable { var reports: [ResearchRow] }
public struct ResearchStarted: Codable, Sendable { public var id: String; public var status: String; public var query: String }
