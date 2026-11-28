import XCTest
@testable import JarvisCore

final class AppVersionTests: XCTestCase {
    private var repoRoot: URL {
        URL(fileURLWithPath: #filePath).deletingLastPathComponent()   // JarvisCoreTests
            .deletingLastPathComponent().deletingLastPathComponent()   // Tests, macos
            .deletingLastPathComponent().deletingLastPathComponent()   // apps, repo root
    }

    func testMatchesVersionFile() throws {
        let file = repoRoot.appendingPathComponent("VERSION")
        let v = try String(contentsOf: file, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        XCTAssertEqual(AppVersion.current, v, "run scripts/version.sh bump to keep AppVersion.swift in step with VERSION")
    }

    func testBuildNumberFollowsVersion() {
        let p = AppVersion.current.split(separator: ".").compactMap { Int($0) }
        XCTAssertEqual(p.count, 3)
        XCTAssertEqual(AppVersion.build, p[0] * 10000 + p[1] * 100 + p[2])
    }

    func testBridgeMismatch() {
        XCTAssertFalse(AppVersion.bridgeMismatch(nil))
        XCTAssertFalse(AppVersion.bridgeMismatch(""))
        XCTAssertFalse(AppVersion.bridgeMismatch(AppVersion.running))
        XCTAssertTrue(AppVersion.bridgeMismatch("0.0.1-old"))
    }
}
