// SPDX-License-Identifier: AGPL-3.0-only
// Email with triage and drafts, ported from Odysseus (routes/email, src/builtin_actions.py email triage). See NOTICE.
import Foundation

public struct MailAccount: Codable, Sendable, Equatable {
    public var imapHost: String?
    public var imapPort: Int?
    public var smtpHost: String?
    public var smtpPort: Int?
    public var smtpSecurity: String?
    public var username: String?
    public var fromAddress: String?
    public var displayName: String?
    public var configured: Bool
    public var offline: Bool?
}

/// Odysseus urgency verdict: 0 trivial, 1 informational, 2 reply within a day, 3 urgent.
public struct MailTriage: Codable, Sendable, Equatable {
    public var score: Int
    public var tags: [String]
    public var spam: Bool
    public var reason: String
    public var by: String?
    public var label: String { ["Low", "FYI", "Reply soon", "Urgent"][max(0, min(3, score))] }
}

public struct MailSummary: Codable, Sendable, Identifiable, Equatable {
    public var uid: String
    public var from: String
    /// The sender's display name and address, decoded by the bridge (older bridges leave these out).
    public var fromName: String?
    public var fromEmail: String?
    public var to: String?
    public var subject: String
    public var date: String?
    public var messageId: String?
    public var hasAttachments: Bool?
    public var unread: Bool
    public var flagged: Bool
    public var snippet: String
    public var triage: MailTriage?
    public var id: String { uid }
}

public struct MailList: Codable, Sendable { public var messages: [MailSummary] }

public struct MailAttachment: Codable, Sendable, Equatable, Hashable { public var name: String; public var type: String; public var size: Int }

public struct MailMessage: Codable, Sendable, Equatable {
    public var uid: String
    public var from: String
    public var to: String?
    public var cc: String?
    public var subject: String
    public var date: String?
    public var messageId: String?
    public var references: String?
    public var replyTo: String?
    public var fromName: String?
    public var fromEmail: String?
    /// Plain text (the text part, or the HTML part with tags removed). Used for summaries and when there is no HTML.
    public var body: String
    /// The HTML part after the bridge's sanitizer (no scripts, frames, forms or event handlers; cid: images inlined).
    public var html: String?
    /// The HTML refers to remote images or styles, which stay blocked until the person asks for them.
    public var remoteContent: Bool?
    public var attachments: [MailAttachment]
}

public struct MailTriageResult: Codable, Sendable { public var verdicts: [String: MailTriage]; public var failed: [String] }

/// An AI reply ready to edit; nothing is sent until the user presses Send and confirms.
public struct MailReplyDraft: Codable, Sendable, Equatable {
    public var body: String
    public var to: String
    public var subject: String
    public var inReplyTo: String
    public var references: String
}
