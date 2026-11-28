import XCTest
@testable import JarvisCore

final class ChatEditingTests: XCTestCase {
    private func convo() -> [ChatMessage] {
        var u1 = ChatMessage(role: "user", content: "first"); u1.attachments = [Attachment(name: "a.txt", kind: "text", bytes: 3, text: "abc")]
        return [u1, ChatMessage(role: "assistant", content: "one", model: "m1"),
                ChatMessage(role: "user", content: "second"), ChatMessage(role: "assistant", content: "two", model: "m1")]
    }

    func testRegenerateDropsOnlyTheTrailingAnswer() {
        let m = convo()
        let h = ChatEditing.historyForRegenerate(m)!
        XCTAssertEqual(h.map(\.content), ["first", "one", "second"])
        XCTAssertEqual(h.last?.id, m[2].id)
        XCTAssertEqual(ChatEditing.historyForRegenerate(Array(m[...2]))?.count, 3)               // an answer that never arrived: re-run the question
        XCTAssertNil(ChatEditing.historyForRegenerate([]))
        XCTAssertNil(ChatEditing.historyForRegenerate([ChatMessage(role: "assistant", content: "hi")]))
    }

    func testEditCutsEverythingAfterAndKeepsAttachments() {
        let m = convo()
        let h = ChatEditing.historyForEdit(m, id: m[0].id, newText: "  first, but better  ")!
        XCTAssertEqual(h.count, 1); XCTAssertEqual(h[0].content, "first, but better"); XCTAssertEqual(h[0].id, m[0].id)
        XCTAssertEqual(h[0].attachments?.first?.name, "a.txt")
        XCTAssertEqual(ChatEditing.historyForEdit(m, id: m[2].id, newText: "2nd")?.map(\.content), ["first", "one", "2nd"])
        XCTAssertNil(ChatEditing.historyForEdit(m, id: m[1].id, newText: "x"), "answers cannot be edited")
        XCTAssertNil(ChatEditing.historyForEdit(m, id: m[0].id, newText: "   "), "empty text is refused")
        XCTAssertNil(ChatEditing.historyForEdit(m, id: UUID(), newText: "x"))
        XCTAssertEqual(ChatEditing.lastUserID(m), m[2].id)
    }

    func testModelKeySplitting() {
        XCTAssertEqual(ChatEditing.splitModelKey("127.0.0.1:11434|qwen3.5:4b")?.model, "qwen3.5:4b")
        XCTAssertEqual(ChatEditing.splitModelKey("ep|hf.co/a|b")?.model, "hf.co/a|b")                    // only the first bar separates
        XCTAssertNil(ChatEditing.splitModelKey("nobar")); XCTAssertNil(ChatEditing.splitModelKey(nil)); XCTAssertNil(ChatEditing.splitModelKey("|m"))
    }
}
