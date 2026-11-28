import Foundation

/// Pure helpers for re-running a conversation: regenerate the last answer, or edit a sent message and resend from there.
/// Both return the history to send (ending with the user's message) or nil when there is nothing to re-run.
public enum ChatEditing {
    /// Drops the trailing answer(s) so the last user message can be answered again.
    public static func historyForRegenerate(_ messages: [ChatMessage]) -> [ChatMessage]? {
        var out = messages
        while let last = out.last, last.role != "user" { out.removeLast() }
        return out.isEmpty ? nil : out
    }

    /// Replaces the text of one user message and cuts everything after it (the old answers no longer follow from it).
    /// The message keeps its id and attachments. Empty text is refused.
    public static func historyForEdit(_ messages: [ChatMessage], id: UUID, newText: String) -> [ChatMessage]? {
        let text = newText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, let i = messages.firstIndex(where: { $0.id == id && $0.role == "user" }) else { return nil }
        var out = Array(messages[...i])
        out[i].content = text
        out[i].createdAt = Date()
        return out
    }

    /// The id of the last user message, the only one whose answer "Regenerate" re-runs.
    public static func lastUserID(_ messages: [ChatMessage]) -> UUID? { messages.last { $0.role == "user" }?.id }

    /// "endpoint|model" -> (endpoint, model), or nil for anything else.
    public static func splitModelKey(_ key: String?) -> (endpoint: String, model: String)? {
        guard let key else { return nil }
        let parts = key.split(separator: "|", maxSplits: 1).map(String.init)
        guard parts.count == 2, !parts[0].isEmpty, !parts[1].isEmpty else { return nil }
        return (parts[0], parts[1])
    }
}
