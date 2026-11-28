// SPDX-License-Identifier: AGPL-3.0-only
// Workspace features ported from Odysseus (github.com/odysseus-dev/odysseus, AGPL-3.0). See NOTICE.
import Foundation

/// Settings → Learning: automatic memory and the self-improving skill library.
public struct LearningStatus: Codable, Sendable, Equatable {
    public var autoMemory: Bool
    public var autoSkills: Bool
    public var skillReview: Bool
    public var useSkills: Bool
    public var skills: Int?
}

public struct SkillRecord: Codable, Sendable, Equatable, Identifiable {
    public var name: String
    public var description: String
    public var category: String
    public var tags: [String]
    public var status: String                 // draft | published | disabled
    public var confidence: Double
    public var source: String                 // learned | user | imported
    public var whenToUse: String
    public var procedure: [String]
    public var pitfalls: [String]
    public var uses: Int
    public var lastUsed: Double?
    public var auditVerdict: String?          // pass | needs_work | fail | improved | nil
    public var auditSummary: String?
    public var improvements: Int?
    public var id: String { name }
}

public struct SkillList: Codable, Sendable { public var skills: [SkillRecord] }
public struct SkillDetail: Codable, Sendable { public var skill: SkillRecord; public var markdown: String? }
