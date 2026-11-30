import XCTest
@testable import JarvisCore

final class BridgeSetupTests: XCTestCase {
    private let support = URL(fileURLWithPath: "/tmp/does-not-matter/JarvisOS")

    func testParsesPythonVersionOutput() {
        XCTAssertEqual(BridgeSetup.parseVersion("Python 3.12.4")?.description, "3.12.4")
        XCTAssertEqual(BridgeSetup.parseVersion("Python 3.13.0rc1\n")?.description, "3.13.0")
        XCTAssertEqual(BridgeSetup.parseVersion("Python 3.11")?.description, "3.11.0")
        XCTAssertNil(BridgeSetup.parseVersion("xcode-select: note: no developer tools were found"))
        XCTAssertTrue(BridgeSetup.parseVersion("Python 3.9.6")! < BridgeSetup.minimumVersion)
        XCTAssertFalse(BridgeSetup.parseVersion("Python 3.11.0")! < BridgeSetup.minimumVersion)
    }

    func testDownloadedPythonComesFirstAndTheSystemStubOnlyWithDeveloperTools() {
        let bare = BridgeSetup.candidatePaths(home: "/Users/chandra", supportDir: support, fileExists: { _ in false })
        XCTAssertEqual(bare.first, BridgeSetup.standalonePython(support).path)
        XCTAssertFalse(bare.contains("/usr/bin/python3"), "on a bare Mac /usr/bin/python3 opens an install dialog")
        XCTAssertEqual(Set(bare).count, bare.count)
        XCTAssertTrue(bare.contains("/opt/homebrew/bin/python3.12"))
        let withCLT = BridgeSetup.candidatePaths(home: "/Users/chandra", supportDir: support,
                                                 fileExists: { $0 == "/Library/Developer/CommandLineTools/usr/bin/python3" })
        XCTAssertEqual(withCLT.last, "/usr/bin/python3")
    }

    func testStandalonePythonIsPinnedToGitHubWithAChecksum() {
        for arm in [true, false] {
            let a = BridgeSetup.standaloneAsset(arm64: arm)
            XCTAssertEqual(a.url.scheme, "https"); XCTAssertEqual(a.url.host, "github.com")
            XCTAssertTrue(a.url.path.contains(arm ? "aarch64-apple-darwin" : "x86_64-apple-darwin"))
            XCTAssertTrue(a.url.path.contains(BridgeSetup.standaloneVersion))
            XCTAssertEqual(a.sha256.count, 64)
        }
    }

    /// The packages the wizard installs must be the bridge's real dependencies.
    func testRequiredPackagesMatchPyproject() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        let toml = try String(contentsOf: root.appendingPathComponent("services/python/pyproject.toml"), encoding: .utf8)
        let line = try XCTUnwrap(toml.split(separator: "\n").first { $0.hasPrefix("dependencies") })
        let deps = line.split(separator: "\"").enumerated().filter { $0.offset % 2 == 1 }.map { String($0.element) }
        XCTAssertEqual(deps, BridgeSetup.requiredPackages)
        XCTAssertEqual(BridgeSetup.requiredModules.count, BridgeSetup.requiredPackages.count)
    }

    func testBundledPythonArchiveNameMatchesTheRelease() {
        XCTAssertEqual(BridgeSetup.standaloneFileName(arm64: true), "cpython-3.12.16+20261124-aarch64-apple-darwin-install_only_stripped.tar.gz")
        XCTAssertNil(BridgeSetup.bundledPythonArchive(resources: URL(fileURLWithPath: "/nonexistent")))
        XCTAssertNil(BridgeSetup.bundledPythonArchive(resources: nil))
    }

    func testChecksumOfAFile() throws {
        let f = FileManager.default.temporaryDirectory.appendingPathComponent("bridge-setup-sha-\(UUID().uuidString)")
        try Data("abc".utf8).write(to: f); defer { try? FileManager.default.removeItem(at: f) }
        XCTAssertEqual(try BridgeSetup.sha256Hex(of: f), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    }

    func testRunCollectsOutputAndExitStatus() async {
        let r = await BridgeSetup.run("/bin/sh", ["-c", "echo one; echo two >&2; exit 3"], timeout: 10)
        XCTAssertEqual(r.status, 3)
        XCTAssertTrue(r.output.contains("one") && r.output.contains("two"))
        let missing = await BridgeSetup.run("/nonexistent/python3", [], timeout: 5)
        XCTAssertNotEqual(missing.status, 0)
    }

    func testMissingModulesIsNilWithoutPython() async {
        let r = await BridgeSetup.missingModules(python: "/nonexistent/python3", bundledBridgePath: nil)
        XCTAssertNil(r)
    }

    /// A whole fresh install into a scratch folder: download Python, make the venv, install packages, load the bridge.
    /// Uses the network, so it runs only with JARVIS_SETUP_E2E=<scratch folder>.
    func testFreshInstallEndToEnd() async throws {
        guard let dir = ProcessInfo.processInfo.environment["JARVIS_SETUP_E2E"] else { throw XCTSkip("set JARVIS_SETUP_E2E to run") }
        let support = URL(fileURLWithPath: dir).appendingPathComponent("JarvisOS")
        try? FileManager.default.removeItem(at: support)
        let log: @Sendable (String) -> Void = { print("  setup: \($0)") }
        let resources = ProcessInfo.processInfo.environment["JARVIS_SETUP_RESOURCES"].map { URL(fileURLWithPath: $0) }
        let py: BridgeSetup.PythonCandidate
        if let archive = BridgeSetup.bundledPythonArchive(resources: resources) {
            py = try await BridgeSetup.installBundledPython(archive: archive, supportDir: support, log: log)
        } else {
            py = try await BridgeSetup.installStandalonePython(supportDir: support, log: log)
        }
        XCTAssertEqual(py.version.description, BridgeSetup.standaloneVersion)
        let found = await BridgeSetup.findPython(supportDir: support)
        XCTAssertEqual(found?.path, py.path)
        try await BridgeSetup.ensureVenv(base: py, supportDir: support, log: log)
        let src = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("services/python/src").path
        let before = await BridgeSetup.missingModules(python: BridgeSetup.venvPython(support).path, bundledBridgePath: src)
        XCTAssertEqual(Set(before ?? []), Set(BridgeSetup.requiredModules))
        let wheels = ProcessInfo.processInfo.environment["JARVIS_SETUP_WHEELS"].map { URL(fileURLWithPath: $0) }
        let offline = await wheels.asyncMap { await BridgeSetup.installFromBundledWheels(wheels: $0, supportDir: support, log: log) } ?? false
        if wheels != nil { XCTAssertTrue(offline, "bundled wheels should fit the standalone Python") }
        if !offline { try await BridgeSetup.installFromPyPI(supportDir: support, log: log) }
        let after = await BridgeSetup.missingModules(python: BridgeSetup.venvPython(support).path, bundledBridgePath: src)
        XCTAssertEqual(after, [])
    }
}

private extension Optional {
    func asyncMap<T>(_ f: (Wrapped) async -> T) async -> T? { if let w = self { return await f(w) }; return nil }
}
