import XCTest
@testable import JarvisCore

final class MeetingsTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures"), "missing fixture \(name)")
        return try Data(contentsOf: url)
    }
    private var decoder: JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testDecodesTheBridgeMeetingRoutes() throws {
        let list = try decoder.decode(MeetingList.self, from: fixture("meetings")).meetings
        XCTAssertEqual(list.map(\.title), ["Release sync"])
        XCTAssertEqual(list[0].statusLabel, "12 min"); XCTAssertFalse(list[0].isWorking)
        let m = try decoder.decode(Meeting.self, from: fixture("meeting"))
        XCTAssertEqual(m.transcript?.map(\.speaker), ["Others", "You"])
        XCTAssertTrue(m.summary?.hasPrefix("## Summary") == true)
        let s = try decoder.decode(Meeting.self, from: fixture("meeting_started"))
        XCTAssertEqual(s.status, "recording"); XCTAssertEqual(s.files?["you"], "STATE/meetings/a1b2c3d4e5f6/you.wav")
        XCTAssertNotNil(s.audioDir)
    }
}
