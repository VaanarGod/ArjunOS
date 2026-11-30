import XCTest
@testable import JarvisCore

/// Chat rows for Calendar and Apple Notes, decoded from the events the bridge sends (tools/apple.py via chat/orchestrator.py).
final class AppleAppsChatTests: XCTestCase {
    private func row(_ json: String) throws -> MessageActivity {
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        var msg = ChatMessage(role: "assistant", content: "")
        _ = ChatReducer.apply(try d.decode(ChatEvent.self, from: Data(json.utf8)), to: &msg)
        return try XCTUnwrap(msg.activity?.last)
    }

    func testEventAdded() throws {
        let a = try row(#"{"tool":{"id":1,"name":"calendar","args":{"title":"Dentist","start":"2026-12-04T15:00","end":"2026-12-04T16:00","all_day":false,"location":null,"notes":null,"calendar":"Home"},"status":"done"}}"#)
        XCTAssertEqual(a.kind, "calendar"); XCTAssertEqual(a.title, "Added to Calendar"); XCTAssertEqual(a.detail, "Dentist · 2026-12-04 15:00 · Home")
    }

    func testNoteSavedAppendedAndRead() throws {
        XCTAssertEqual(try row(#"{"tool":{"id":1,"name":"apple_notes","args":{"title":"Groceries","folder":"Notes"},"status":"done","output":"- milk"}}"#).title, "Saved to Apple Notes")
        XCTAssertEqual(try row(#"{"tool":{"id":2,"name":"apple_notes","args":{"title":"Groceries","appended":true},"status":"done"}}"#).title, "Added to a note")
        XCTAssertEqual(try row(#"{"tool":{"id":3,"name":"apple_notes","args":{"read":"packing","count":1},"status":"done"}}"#).title, "Read your notes")
        let err = try row(#"{"tool":{"id":4,"name":"calendar","args":{"kind":"event_create"},"status":"error","error":"ArjunOS isn't allowed to use Calendar yet."}}"#)
        XCTAssertEqual(err.status, "error"); XCTAssertEqual(err.title, "Calendar didn't work")
    }
}
