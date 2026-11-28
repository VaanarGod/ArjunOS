// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Workspace → Documents: the final AI-edit events the bridge sends, and the library rows.
final class WorkspaceDocumentsTests: XCTestCase {
    private func decoder() -> JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testEditAndSuggestEventsDecode() throws {
        let edit = try decoder().decode(DocAIEvent.self, from: Data(#"{"done": true, "action": "edit", "applied": 1, "document": {"id": "a1", "title": "Story", "language": "markdown", "content": "The dog sat.", "version": 2, "archived": false, "created_at": "2026-11-27T19:00:00", "updated_at": "2026-11-27T19:01:00", "version_count": 2}, "previous": "The cat sat."}"#.utf8))
        XCTAssertEqual(edit.action, "edit"); XCTAssertEqual(edit.document?.version, 2); XCTAssertEqual(edit.previous, "The cat sat.")
        let sug = try decoder().decode(DocAIEvent.self, from: Data(#"{"done": true, "action": "suggest", "suggestions": [{"id": "sugg-1", "find": "The end.", "replace": "Fin.", "reason": "shorter"}]}"#.utf8))
        XCTAssertEqual(sug.suggestions?.first?.replace, "Fin.")
    }

    func testErrorsDecodeAsStringOrObject() throws {
        let a = try decoder().decode(DocAIEvent.self, from: Data(#"{"done": true, "action": "failed", "error": "None of the FIND blocks matched.", "invalid": [{"number": 1, "matches": 0, "find": "x", "hint": ""}]}"#.utf8))
        XCTAssertEqual(a.error?.text, "None of the FIND blocks matched."); XCTAssertEqual(a.invalid?.first?.number, 1)
        let b = try decoder().decode(DocAIEvent.self, from: Data(#"{"error": {"kind": "model", "message": "timed out"}}"#.utf8))
        XCTAssertEqual(b.error?.text, "timed out")
    }

    func testLibraryDecodes() throws {
        let l = try decoder().decode(DocLibrary.self, from: Data(#"{"documents": [{"id": "a1", "title": "Story", "language": "markdown", "version": 2, "archived": false, "created_at": "x", "updated_at": "y", "words": 3}]}"#.utf8))
        XCTAssertEqual(l.documents.first?.words, 3)
    }
}
