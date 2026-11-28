import XCTest
@testable import JarvisCore

final class CrewHistoryTests: XCTestCase {
    private func tempDir() -> URL { FileManager.default.temporaryDirectory.appendingPathComponent("crew-\(UUID().uuidString)") }

    func testSaveListReloadAcrossInstances() throws {
        let dir = tempDir()
        let s = try CrewHistoryStore(directory: dir)
        var r = CrewRunRecord(kind: .crew, title: "Compare the PDFs", task: "Compare the PDFs\nin detail")
        r.finalText = "They differ in scope."; r.reports = [.init(title: "Worker 1", model: "e|m", state: "done", text: "report")]
        try s.save(r)
        var g = CrewRunRecord(kind: .group, title: "Debate")
        g.updatedAt = r.updatedAt.addingTimeInterval(10)
        g.messages = [.init(speaker: "user", name: "You", text: "Tabs or spaces?")]
        try s.save(g)
        let reopened = try CrewHistoryStore(directory: dir)
        XCTAssertEqual(reopened.summaries().map(\.id), [g.id, r.id])           // newest first
        XCTAssertEqual(reopened.load(r.id)?.reports.first?.text, "report")
        XCTAssertEqual(reopened.load(g.id)?.messages.first?.text, "Tabs or spaces?")
    }

    func testDeleteRemovesFileAndEntry() throws {
        let s = try CrewHistoryStore(directory: tempDir())
        let r = CrewRunRecord(kind: .crew, title: "x")
        try s.save(r)
        XCTAssertTrue(s.delete(r.id).isEmpty)
        XCTAssertNil(s.load(r.id))
    }

    func testIndexIsRebuiltWhenMissing() throws {
        let dir = tempDir()
        let s = try CrewHistoryStore(directory: dir)
        let r = CrewRunRecord(kind: .crew, title: "y")
        try s.save(r)
        try FileManager.default.removeItem(at: dir.appendingPathComponent("index.json"))
        XCTAssertEqual(try CrewHistoryStore(directory: dir).summaries().map(\.id), [r.id])
    }

    func testResavingUpdatesInPlace() throws {
        let s = try CrewHistoryStore(directory: tempDir())
        var r = CrewRunRecord(kind: .crew, title: "z")
        try s.save(r)
        r.finished = true; r.updatedAt = Date().addingTimeInterval(5)
        let list = try s.save(r)
        XCTAssertEqual(list.count, 1)
        XCTAssertTrue(list[0].finished)
    }

    func testTitleIsFirstLineShortened() {
        XCTAssertEqual(CrewRunRecord.title(for: "  \n", fallback: "Crew run"), "Crew run")
        XCTAssertEqual(CrewRunRecord.title(for: "Read these\nand more", fallback: ""), "Read these")
        XCTAssertEqual(CrewRunRecord.title(for: String(repeating: "a", count: 80), fallback: "").count, 60)
    }
}
