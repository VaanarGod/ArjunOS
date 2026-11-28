import XCTest
@testable import JarvisCore

final class KnowledgeSourcesTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        try Data(contentsOf: XCTUnwrap(Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures")))
    }
    private var decoder: JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testKnowledgeSettingsDecodeFromTheRealSettingsResponse() throws {
        let k = try decoder.decode(KnowledgeSettings.self, from: fixture("settings"))
        XCTAssertFalse(k.knowledgeEnabled); XCTAssertFalse(k.knowledgeConsented)                 // off and unconsented by default
        XCTAssertEqual(k.knowledgeImessageChats, []); XCTAssertEqual(k.knowledgeSchedule, "off"); XCTAssertTrue(k.knowledgeScheduleAcOnly)
    }

    func testPatchSendsOnlyWhatChanged() throws {
        var p = KnowledgeSettingsPatch(); p.knowledgeImessageChats = ["chat1"]; p.knowledgeScheduleMinFreeMb = 4000
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase; e.outputFormatting = .sortedKeys
        XCTAssertEqual(String(data: try e.encode(p), encoding: .utf8), #"{"knowledge_imessage_chats":["chat1"],"knowledge_schedule_min_free_mb":4000}"#)
    }

    func testChatRowsAndSelectionRules() throws {
        let rows = try decoder.decode(KnowledgeChatList.self, from: Data(#"{"chats":[{"id":"a","name":"Mum","is_group":false,"messages":12,"last_active":1700000000,"saved":true},{"id":"b","name":"Team","is_group":true,"messages":3,"last_active":1700000000}]}"#.utf8)).chats
        XCTAssertEqual(rows.map(\.id), ["a", "b"]); XCTAssertTrue(rows[1].isGroup); XCTAssertNil(rows[1].saved)
        XCTAssertEqual(ChatSelection.toggled(["*"], id: "a", on: true), ["a"], "picking one chat replaces 'all'")
        XCTAssertEqual(ChatSelection.toggled(["a", "b"], id: "a", on: false), ["b"])
        XCTAssertEqual(ChatSelection.toggled(["a"], id: "a", on: true), ["a"])
        XCTAssertEqual(ChatSelection.pruned(["gone", "b", "a"], available: rows), ["a", "b"], "deleted chats drop out")
        XCTAssertEqual(ChatSelection.pruned(["*"], available: []), ["*"])
        XCTAssertEqual(ChatSelection.summary([]), "No chats chosen"); XCTAssertEqual(ChatSelection.summary(["*"]), "All chats"); XCTAssertEqual(ChatSelection.summary(["a", "b"]), "2 chats")
    }

    func testFolderRules() {
        XCTAssertEqual(KnowledgeFolders.adding([], "downloads"), ["downloads"])
        XCTAssertEqual(KnowledgeFolders.adding(["downloads"], "downloads"), ["downloads"])
        XCTAssertEqual(KnowledgeFolders.adding([], "relative/path"), [], "only presets or absolute paths")
        XCTAssertEqual(KnowledgeFolders.adding([], "/Users/me/Papers"), ["/Users/me/Papers"])
        XCTAssertEqual(KnowledgeFolders.adding(Array(repeating: "/x", count: 20).enumerated().map { "/x\($0.offset)" }, "/y").count, 20)
        XCTAssertEqual(KnowledgeFolders.label("desktop"), "Desktop")
    }

    func testSourceCheckRows() throws {
        let s = try decoder.decode(KnowledgeSourceCheckList.self, from: Data(#"{"sources":[{"source":"imessage","label":"Messages","ready":false,"message":"needs Full Disk Access"}]}"#.utf8)).sources
        XCTAssertEqual(s.first?.id, "imessage|Messages"); XCTAssertEqual(s.first?.ready, false)
    }
}
