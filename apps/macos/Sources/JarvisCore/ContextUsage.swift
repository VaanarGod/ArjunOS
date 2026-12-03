import Foundation

/// How full a chat's context window is, for the bar above the composer, and which turns "Compact" folds into a summary.
/// Uses the engine's own token count from the last reply when there is one, plus an estimate for anything added since;
/// otherwise an estimate with the bridge's figures (3.2 characters per token, room for instructions), so it errs on the full side.
public enum ContextUsage {
    public static let charsPerToken = 3.2           // same as the bridge (chat/budget.py)
    public static let overheadTokens = 1400         // instructions, tool descriptions, profile, memory notes
    public static let summaryHeader = "**Summary of the earlier conversation** _(compacted to free context)_\n\n"

    /// What the last finished reply reported: tokens the window held and how many messages the chat had then.
    public struct Report: Equatable, Sendable {
        public var used: Int; public var window: Int?; public var messageCount: Int
        public init(used: Int, window: Int?, messageCount: Int) { self.used = used; self.window = window; self.messageCount = messageCount }
    }

    public static func tokens(_ messages: some Collection<ChatMessage>) -> Int {
        let chars = messages.reduce(0) { n, m in n + m.content.count + (m.attachments ?? []).reduce(0) { $0 + ($1.text?.count ?? 0) } }
        return Int((Double(chars) / charsPerToken).rounded(.up))
    }

    /// Tokens the next message will start from. `estimated` is true when no engine count backs it.
    public static func used(messages: [ChatMessage], report: Report?) -> (tokens: Int, estimated: Bool) {
        if let r = report, r.used > 0, r.messageCount <= messages.count {
            let added = messages[r.messageCount...]
            return (r.used + tokens(added), !added.isEmpty)
        }
        return (messages.isEmpty ? 0 : overheadTokens + tokens(messages), true)
    }

    /// 0…1 of the window (nil when the window is unknown).
    public static func fraction(used: Int, window: Int?) -> Double? {
        guard let w = window, w > 0 else { return nil }
        return min(1, max(0, Double(used) / Double(w)))
    }

    /// The turns to summarise and the ones kept word for word (the latest question and its answer).
    /// nil when there is too little to compact.
    public static func split(_ messages: [ChatMessage]) -> (fold: [ChatMessage], keep: [ChatMessage])? {
        var keepFrom = messages.count
        if let lastUser = messages.lastIndex(where: { $0.role == "user" }) { keepFrom = lastUser }
        let fold = Array(messages[..<keepFrom]).filter { !$0.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
        guard fold.count >= 2 else { return nil }
        return (fold, Array(messages[keepFrom...]))
    }
}
