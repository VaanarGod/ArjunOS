import XCTest
@testable import JarvisCore

final class ChatStatusTests: XCTestCase {
    private func convo(_ title: String, ago: TimeInterval) -> Conversation {
        var c = Conversation(title: title); c.updatedAt = Date(timeIntervalSince1970: 1_000_000 - ago); return c
    }

    func testOnlyTheStreamingChatIsActiveAndApprovalsMakeItWait() {
        let a = UUID(), b = UUID()
        XCTAssertEqual(ChatRunStatus.of(a, streamingID: nil, approvalsPending: true), .idle)
        XCTAssertEqual(ChatRunStatus.of(a, streamingID: a, approvalsPending: false), .streaming)
        XCTAssertEqual(ChatRunStatus.of(a, streamingID: a, approvalsPending: true), .waiting)
        XCTAssertEqual(ChatRunStatus.of(b, streamingID: a, approvalsPending: true), .idle)
    }

    func testActiveChatSortsFirstThenNewestFirst() {
        let old = convo("old", ago: 300), mid = convo("mid", ago: 200), new = convo("new", ago: 100)
        let input = [mid, new, old]
        XCTAssertEqual(ChatRunStatus.sorted(input, streamingID: nil, approvalsPending: false).map(\.title), ["new", "mid", "old"])
        XCTAssertEqual(ChatRunStatus.sorted(input, streamingID: old.id, approvalsPending: false).map(\.title), ["old", "new", "mid"])
        XCTAssertEqual(ChatRunStatus.sorted(input, streamingID: old.id, approvalsPending: true).map(\.title), ["old", "new", "mid"])
    }

    func testEqualTimestampsKeepTheirOrder() {
        let a = convo("a", ago: 50), b = convo("b", ago: 50)
        XCTAssertEqual(ChatRunStatus.sorted([a, b], streamingID: nil, approvalsPending: false).map(\.title), ["a", "b"])
        XCTAssertEqual(ChatRunStatus.sorted([b, a], streamingID: nil, approvalsPending: false).map(\.title), ["b", "a"])
    }
}
