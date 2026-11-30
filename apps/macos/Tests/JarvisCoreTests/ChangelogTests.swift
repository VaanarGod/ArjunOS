import XCTest
@testable import JarvisCore

final class ChangelogTests: XCTestCase {
    func testParsesReleasesAndSkipsEmptyOnes() {
        let text = "# Changelog\n\nIntro.\n\n## [Unreleased]\n\n## [0.2.0] - 2026-11-30\n\n### Added\n- Name your assistant.\n\n### Fixed\n- A crash.\n\n## [0.1.0] - 2026-11-11\n\n- First release.\n"
        let r = Changelog.parse(text)
        XCTAssertEqual(r.map(\.version), ["0.2.0", "0.1.0"], "an empty Unreleased section is left out")
        XCTAssertEqual(r[0].date, "2026-11-30")
        XCTAssertTrue(r[0].notes.hasPrefix("### Added\n- Name your assistant."))
        XCTAssertTrue(r[0].notes.hasSuffix("- A crash."))
    }

    /// The repo's own changelog has a section for the current version (scripts/version.sh bump makes it).
    func testRepoChangelogHasTheCurrentVersion() {
        let r = Changelog.load(bundle: Bundle(for: Self.self))
        XCTAssertTrue(r.contains { $0.version == AppVersion.current }, "CHANGELOG.md needs a ## [\(AppVersion.current)] section")
    }
}
