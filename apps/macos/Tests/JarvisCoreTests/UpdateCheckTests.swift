import XCTest
@testable import JarvisCore

final class UpdateCheckTests: XCTestCase {
    private let sample = #"""
    {"tag_name":"v0.3.0","name":"ArjunOS 0.3.0","body":"### Added\n- Things.","html_url":"https://github.com/VaanarGod/ArjunOS/releases/tag/v0.3.0",
     "assets":[{"name":"notes.txt","size":3,"browser_download_url":"https://x/notes.txt"},
               {"name":"ArjunOS-0.3.0.dmg","size":5172351,"digest":"sha256:8aa2eccd1419e37cb144c52fa06e439036140d16e760e758f08e4c6f9fa1bf39",
                "browser_download_url":"https://github.com/VaanarGod/ArjunOS/releases/download/v0.3.0/ArjunOS-0.3.0.dmg"}]}
    """#

    func testParsesTheReleaseAndItsDmg() throws {
        let r = try UpdateCheck.parse(Data(sample.utf8))
        XCTAssertEqual(r.version, "0.3.0"); XCTAssertEqual(r.dmgName, "ArjunOS-0.3.0.dmg"); XCTAssertEqual(r.dmgBytes, 5_172_351)
        XCTAssertEqual(r.dmgSHA256?.count, 64); XCTAssertTrue(r.notes.contains("Things"))
        XCTAssertEqual(UpdateCheck.compare(r, current: "0.2.0"), .available(r))
        XCTAssertEqual(UpdateCheck.compare(r, current: "0.3.0"), .upToDate(latest: "0.3.0"))
        XCTAssertEqual(UpdateCheck.compare(r, current: "0.10.0"), .upToDate(latest: "0.3.0"), "compares numbers, not text")
        XCTAssertThrowsError(try UpdateCheck.parse(Data(#"{"message":"Not Found"}"#.utf8)))
    }

    func testVersionsFromTags() {
        XCTAssertEqual(UpdateCheck.version(of: "v1.2.3")?.description, "1.2.3")
        XCTAssertEqual(UpdateCheck.version(of: "ArjunOS 0.3")?.description, "0.3.0")
        XCTAssertNil(UpdateCheck.version(of: "latest"))
    }

    func testAutomaticCheckIsOffByDefaultAndDaily() throws {
        let d = try XCTUnwrap(UserDefaults(suiteName: "update-test-\(UUID().uuidString)"))
        XCTAssertFalse(UpdateCheck.autoCheckDue(defaults: d))
        d.set(true, forKey: UpdateCheck.autoKey); XCTAssertTrue(UpdateCheck.autoCheckDue(defaults: d))
        let now = Date(); d.set(now.timeIntervalSince1970 - 3600, forKey: UpdateCheck.lastKey)
        XCTAssertFalse(UpdateCheck.autoCheckDue(defaults: d, now: now))
        d.set(now.timeIntervalSince1970 - 90_000, forKey: UpdateCheck.lastKey)
        XCTAssertTrue(UpdateCheck.autoCheckDue(defaults: d, now: now))
    }
}
