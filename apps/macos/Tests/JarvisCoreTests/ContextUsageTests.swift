import XCTest
@testable import JarvisCore

final class ContextUsageTests: XCTestCase {
    private func m(_ role: String, _ text: String) -> ChatMessage { ChatMessage(role: role, content: text) }

    func testEstimateWithoutReportAddsOverhead() {
        let (n, est) = ContextUsage.used(messages: [m("user", String(repeating: "a", count: 320))], report: nil)
        XCTAssertEqual(n, ContextUsage.overheadTokens + 100); XCTAssertTrue(est)
        XCTAssertEqual(ContextUsage.used(messages: [], report: nil).tokens, 0)
    }

    func testReportPlusMessagesAddedSince() {
        let msgs = [m("user", "hi"), m("assistant", "hello"), m("user", String(repeating: "b", count: 32))]
        let r = ContextUsage.Report(used: 900, window: 8192, messageCount: 2)
        XCTAssertEqual(ContextUsage.used(messages: msgs, report: r).tokens, 910)
        XCTAssertFalse(ContextUsage.used(messages: Array(msgs.prefix(2)), report: r).estimated)
        // chat got shorter (edited or compacted): the report no longer applies
        XCTAssertTrue(ContextUsage.used(messages: [msgs[0]], report: r).estimated)
        XCTAssertEqual(ContextUsage.fraction(used: 4096, window: 8192), 0.5)
        XCTAssertNil(ContextUsage.fraction(used: 10, window: nil))
    }

    func testSplitKeepsLatestExchange() throws {
        let msgs = [m("user", "q1"), m("assistant", "a1"), m("user", "q2"), m("assistant", "a2")]
        let s = try XCTUnwrap(ContextUsage.split(msgs))
        XCTAssertEqual(s.fold.map(\.content), ["q1", "a1"]); XCTAssertEqual(s.keep.map(\.content), ["q2", "a2"])
        XCTAssertNil(ContextUsage.split([m("user", "q"), m("assistant", "a")]))
    }

    func testDoneEventDecodesContextFields() throws {
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let ev = try d.decode(ChatEvent.self, from: Data(#"{"done":true,"prompt_tokens":10,"completion_tokens":2,"context_window":8192,"context_used":12}"#.utf8))
        XCTAssertEqual(ev.contextWindow, 8192); XCTAssertEqual(ev.contextUsed, 12)
    }
}
