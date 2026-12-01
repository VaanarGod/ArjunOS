import XCTest
@testable import JarvisCore

final class KnowledgeUsedTests: XCTestCase {
    func testKnowledgeNotesShowAsOneMergedChatActivity() throws {
        var msg = ChatMessage(role: "assistant", content: "")
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        _ = ChatReducer.apply(try d.decode(ChatEvent.self, from: Data(#"{"knowledge_used":[{"path":"People/Devam.md","title":"Devam","heading":null}]}"#.utf8)), to: &msg)
        _ = ChatReducer.apply(try d.decode(ChatEvent.self, from: Data(#"{"knowledge_used":[{"path":"People/Devam.md","title":"Devam","heading":null},{"path":"Topics/GIS.md","title":"GIS","heading":"November 2026"}]}"#.utf8)), to: &msg)
        let a = try XCTUnwrap(msg.activity?.first { $0.kind == "knowledge_used" })
        XCTAssertEqual(a.title, "Used 2 notes from Knowledge")
        XCTAssertEqual(a.detail, "Devam\nGIS › November 2026")
        XCTAssertEqual(msg.activity?.filter { $0.kind == "knowledge_used" }.count, 1)
    }
}
