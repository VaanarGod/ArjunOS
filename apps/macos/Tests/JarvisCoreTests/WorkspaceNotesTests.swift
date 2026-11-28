// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Workspace → Notes: the JSON the bridge sends and the patch bodies the app sends.
final class WorkspaceNotesTests: XCTestCase {
    private func decoder() -> JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }
    private func encoded<T: Encodable>(_ v: T) throws -> [String: Any] {
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase
        return try XCTUnwrap(JSONSerialization.jsonObject(with: e.encode(v)) as? [String: Any])
    }

    func testNotesDecodeWithChecklist() throws {
        let json = #"{"notes": [{"id": "6564b5ab", "title": "Groceries", "content": "Weekly\n- [ ] milk\n- [x] eggs\n", "note_type": "note", "color": "blue", "label": null, "pinned": false, "archived": false, "due_date": "2030-03-04T09:30", "repeat": "weekly", "source": "user", "sort_order": 0, "created_at": "2026-11-27T19:38:24", "updated_at": "2026-11-27T19:38:24", "reminder_id": null, "items": [{"index": 0, "text": "milk", "done": false, "indent": 0}, {"index": 1, "text": "eggs", "done": true, "indent": 0}], "version_count": 0}], "labels": []}"#
        let l = try decoder().decode(NotesList.self, from: Data(json.utf8))
        let n = try XCTUnwrap(l.notes.first)
        XCTAssertEqual(n.items.map(\.text), ["milk", "eggs"]); XCTAssertTrue(n.items[1].done)
        XCTAssertEqual(n.prose, "Weekly"); XCTAssertEqual(n.repeat, "weekly"); XCTAssertEqual(n.dueDate, "2030-03-04T09:30")
        let t = try decoder().decode(OpenTasks.self, from: Data(#"{"tasks": [{"note_id": "6564b5ab", "note_title": "Groceries", "index": 0, "text": "milk", "due_date": null}]}"#.utf8))
        XCTAssertEqual(t.tasks.first?.id, "6564b5ab#0")
    }

    func testPatchSendsOnlyWhatChangedAndCanClear() throws {
        let pin = try encoded(BridgeClient.KeepNotePatch(pinned: true))
        XCTAssertEqual(Set(pin.keys), ["pinned"])
        let clear = try encoded(BridgeClient.KeepNotePatch(content: "x", color: .some(nil), dueDate: .some(nil), baseUpdatedAt: "2026-11-27T19:38:24"))
        XCTAssertTrue(clear["color"] is NSNull); XCTAssertTrue(clear["due_date"] is NSNull)
        XCTAssertEqual(clear["base_updated_at"] as? String, "2026-11-27T19:38:24"); XCTAssertNil(clear["label"])
    }
}
