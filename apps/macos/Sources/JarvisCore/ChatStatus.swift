import Foundation

/// The live state of one chat, shown as a coloured dot in the Dark design's sidebar.
public enum ChatRunStatus: Int, Sendable, Equatable, Comparable {
    case waiting = 0      // paused for the user's approval (orange)
    case streaming = 1    // an answer is being written (blue)
    case idle = 2         // nothing happening (grey)

    public static func < (a: ChatRunStatus, b: ChatRunStatus) -> Bool { a.rawValue < b.rawValue }

    /// The status of the chat `id`, given which chat (if any) is streaming and whether approvals are pending.
    /// Approvals belong to the running answer, so only the streaming chat can be "waiting".
    public static func of(_ id: UUID, streamingID: UUID?, approvalsPending: Bool) -> ChatRunStatus {
        guard let streamingID, streamingID == id else { return .idle }
        return approvalsPending ? .waiting : .streaming
    }

    /// Active chats first (waiting, then streaming), then the rest newest first. Stable for equal keys.
    public static func sorted(_ items: [Conversation], streamingID: UUID?, approvalsPending: Bool) -> [Conversation] {
        items.enumerated().sorted { l, r in
            let a = of(l.element.id, streamingID: streamingID, approvalsPending: approvalsPending)
            let b = of(r.element.id, streamingID: streamingID, approvalsPending: approvalsPending)
            if a != b { return a < b }
            if l.element.updatedAt != r.element.updatedAt { return l.element.updatedAt > r.element.updatedAt }
            return l.offset < r.offset
        }.map(\.element)
    }
}
