import XCTest
@testable import JarvisCore

/// First-launch setup: saved progress, the launch decision, the Ollama/model helpers.
/// Live checks are gated: JARVIS_SETUP_OLLAMA_E2E=1 (a running Ollama with qwen3.5:2b) and
/// JARVIS_SETUP_DL_URL=<http URL of ollama-darwin.tgz on a local server> (pause/resume + checksum).
final class SetupWizardCoreTests: XCTestCase {
    private func tempDir() throws -> URL {
        let base = ProcessInfo.processInfo.environment["TMPDIR"].map(URL.init(fileURLWithPath:)) ?? FileManager.default.temporaryDirectory
        let d = base.appendingPathComponent("setup-tests-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: d) }
        return d
    }

    func testStateSurvivesARestartAndARunningStepBecomesPaused() throws {
        let dir = try tempDir()
        XCTAssertNil(SetupState.load(dir))
        var s = SetupState()
        s.page = 3
        s.set(.python, .done); s.set(.packages, .done); s.set(.model, .running, "Downloading")
        try s.save(dir)
        var back = try XCTUnwrap(SetupState.load(dir))
        XCTAssertEqual(back.page, 3)
        XCTAssertEqual(back.status(.packages), .done)
        back.settleAfterRelaunch()
        XCTAssertEqual(back.status(.model), .paused, "nothing is running it after a quit")
        XCTAssertEqual(back.status(.engine), .pending)
        XCTAssertEqual(back.fraction, 2.0 / 6.0, accuracy: 0.001)
        XCTAssertFalse(back.isFinished)
        try "garbage".write(to: SetupState.file(dir), atomically: true, encoding: .utf8)
        XCTAssertNil(SetupState.load(dir), "an unreadable file is a fresh start, not a crash")
    }

    func testLaunchDecisionChecksTheRealInstallation() {
        var unfinished = SetupState(); unfinished.set(.python, .done)
        var finished = SetupState(); finished.finishedAt = Date()
        // brand-new Mac / new macOS account
        XCTAssertEqual(SetupLaunch.decide(state: nil, legacyDone: false, bridgePythonExists: false, usesSetupPython: true), .fresh)
        // interrupted: resume even though Python already works
        XCTAssertEqual(SetupLaunch.decide(state: unfinished, legacyDone: false, bridgePythonExists: true, usesSetupPython: true), .resume)
        // finished and still installed
        XCTAssertEqual(SetupLaunch.decide(state: finished, legacyDone: false, bridgePythonExists: true, usesSetupPython: true), .launch)
        // finished once, but the environment was deleted: the saved "done" is not trusted
        XCTAssertEqual(SetupLaunch.decide(state: finished, legacyDone: true, bridgePythonExists: false, usesSetupPython: true), .resume)
        // installed by scripts/setup.sh before the wizard existed: launch normally
        XCTAssertEqual(SetupLaunch.decide(state: nil, legacyDone: false, bridgePythonExists: true, usesSetupPython: true), .launch)
        // a developer's own Python is missing: leave it to the bridge banner
        XCTAssertEqual(SetupLaunch.decide(state: nil, legacyDone: true, bridgePythonExists: false, usesSetupPython: false), .launch)
    }

    func testDiskSpaceAndErrorMessages() {
        XCTAssertNil(SetupSupport.spaceProblem(needed: 2_000_000_000, free: 10_000_000_000))
        let msg = SetupSupport.spaceProblem(needed: 2_700_000_000, free: 2_000_000_000)
        XCTAssertNotNil(msg); XCTAssertTrue(msg!.contains("3.7 GB")); XCTAssertTrue(msg!.contains("Free up 1.7 GB"))
        XCTAssertNil(SetupSupport.spaceProblem(needed: 1, free: nil))
        XCTAssertNotNil(SetupSupport.freeBytes(at: URL(fileURLWithPath: "/tmp/does/not/exist/yet")))
        XCTAssertTrue(SetupSupport.describe(URLError(.notConnectedToInternet)).contains("offline"))
        XCTAssertTrue(SetupSupport.describe(URLError(.networkConnectionLost)).contains("Retry"))
    }

    func testOllamaVersionsAndCompatibility() {
        XCTAssertEqual(OllamaSetup.parseVersion("ollama version is 0.40.19")?.description, "0.40.19")
        XCTAssertEqual(OllamaSetup.parseVersion("{\"version\":\"0.19.0-rc1\"}")?.description, "0.19.0")
        XCTAssertNil(OllamaSetup.parseVersion("Warning: could not connect"))
        XCTAssertNil(OllamaSetup.compatibilityProblem(server: .init(0, 40, 19), requires: .init(0, 19, 0)))
        XCTAssertNotNil(OllamaSetup.compatibilityProblem(server: .init(0, 18, 3), requires: nil))
        XCTAssertNotNil(OllamaSetup.compatibilityProblem(server: .init(0, 41, 0), requires: .init(0, 50, 0)))
        XCTAssertTrue(OllamaSetup.has("qwen3.5:2b", in: ["qwen3.5:2b", "gemma3:4b"]))
        XCTAssertTrue(OllamaSetup.has("llama3", in: ["llama3:latest"]))
        XCTAssertFalse(OllamaSetup.has("qwen3.5:2b", in: ["qwen3.5:0.8b"]))
    }

    func testOllamaDownloadIsPinnedAndSigned() {
        let a = OllamaSetup.asset
        XCTAssertEqual(a.url.scheme, "https"); XCTAssertEqual(a.url.host, "github.com")
        XCTAssertTrue(a.url.path.hasPrefix("/ollama/ollama/releases/download/v\(a.version)/"))
        XCTAssertEqual(a.sha256.count, 64); XCTAssertEqual(a.teamID, "3MU9H2V9Y9")
        XCTAssertGreaterThanOrEqual(OllamaSetup.parseVersion(a.version)!, OllamaSetup.minimumVersion)
        let support = URL(fileURLWithPath: "/tmp/x/JarvisOS")
        XCTAssertEqual(OllamaSetup.candidateBinaries(supportDir: support).first, OllamaSetup.managedBinary(support).path, "ArjunOS's own copy first")
    }

    func testPullProgressAddsLayersAndOnlyMovesForward() throws {
        var layers: [String: (Int64, Int64)] = [:], p = OllamaSetup.PullProgress()
        for line in [#"{"status":"pulling manifest"}"#,
                     #"{"status":"pulling a","digest":"sha256:a","total":1000,"completed":200}"#,
                     #"{"status":"pulling b","digest":"sha256:b","total":3000,"completed":0}"#,
                     #"{"status":"pulling a","digest":"sha256:a","total":1000,"completed":1000}"#,
                     #"{"status":"pulling b","digest":"sha256:b","total":3000,"completed":1500}"#,
                     #"{"status":"pulling b","digest":"sha256:b","total":3000}"#,
                     "not json",
                     #"{"status":"success"}"#] {
            try OllamaSetup.fold(line, layers: &layers, into: &p)
        }
        XCTAssertEqual(p.total, 4000); XCTAssertEqual(p.completed, 2500); XCTAssertEqual(p.status, "success")
        XCTAssertEqual(p.fraction, 0.625, accuracy: 0.0001)
        XCTAssertThrowsError(try OllamaSetup.fold(#"{"error":"pull model manifest: file does not exist"}"#, layers: &layers, into: &p))
    }

    func testSetupLogWritesLinesWithoutTheHomeFolder() throws {
        let dir = try tempDir()
        let log = SetupLog(supportDir: dir)
        log.write("Found Python at \(NSHomeDirectory())/x"); log.write("second")
        let text = try String(contentsOf: log.url, encoding: .utf8)
        XCTAssertEqual(text.split(separator: "\n").count, 2)
        XCTAssertTrue(text.contains("~/x")); XCTAssertFalse(text.contains(NSHomeDirectory()))
    }

    // MARK: Live (gated)

    func testLiveOllamaHasTheDefaultModelAndItAnswers() async throws {
        try XCTSkipUnless(ProcessInfo.processInfo.environment["JARVIS_SETUP_OLLAMA_E2E"] == "1", "set JARVIS_SETUP_OLLAMA_E2E=1 with Ollama running")
        let sv = await OllamaSetup.serverVersion(); let v = try XCTUnwrap(sv)
        let nm = await OllamaSetup.installedModels(); let names = try XCTUnwrap(nm)
        XCTAssertTrue(OllamaSetup.has(OllamaSetup.defaultModel, in: names))
        let info = try await OllamaSetup.show(OllamaSetup.defaultModel)
        XCTAssertNil(OllamaSetup.compatibilityProblem(server: v, requires: info.requires))
        XCTAssertTrue(info.capabilities.contains("completion"))
        // pulling what is already there is quick and ends in "success" (also proves the stream parsing)
        let seen = ProgressBox()
        try await OllamaSetup.pullRetrying(OllamaSetup.defaultModel) { seen.set($0) }
        XCTAssertEqual(seen.last?.status, "success")
        let reply = try await OllamaSetup.loadTest(OllamaSetup.defaultModel)
        XCTAssertFalse(reply.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
    }

    func testLiveDownloadPausesResumesAndMatchesTheChecksum() async throws {
        guard let s = ProcessInfo.processInfo.environment["JARVIS_SETUP_DL_URL"], let url = URL(string: s) else { throw XCTSkip("set JARVIS_SETUP_DL_URL") }
        let dir = try tempDir(), target = dir.appendingPathComponent("ollama-darwin.tgz")
        let first = ResumableDownload(url: url, target: target) { _ in }
        let t = Task { try await first.run() }
        try await Task.sleep(nanoseconds: 150_000_000)
        t.cancel()
        _ = try? await t.value
        try await Task.sleep(nanoseconds: 300_000_000)
        let resume = target.appendingPathExtension("resume")
        XCTAssertFalse(FileManager.default.fileExists(atPath: target.path), "paused before the end")
        XCTAssertTrue(FileManager.default.fileExists(atPath: resume.path), "resume data kept for later")
        let got = ProgressBox2()
        let second = ResumableDownload(url: url, target: target) { got.set($0) }
        let file = try await second.run()
        XCTAssertEqual(try BridgeSetup.sha256Hex(of: file), OllamaSetup.asset.sha256)
        XCTAssertFalse(FileManager.default.fileExists(atPath: resume.path))
        XCTAssertEqual(got.last?.total, OllamaSetup.asset.bytes)
    }
}

private final class ProgressBox: @unchecked Sendable {
    private let lock = NSLock(); private var _last: OllamaSetup.PullProgress?
    func set(_ p: OllamaSetup.PullProgress) { lock.lock(); _last = p; lock.unlock() }
    var last: OllamaSetup.PullProgress? { lock.lock(); defer { lock.unlock() }; return _last }
}
private final class ProgressBox2: @unchecked Sendable {
    private let lock = NSLock(); private var _last: ResumableDownload.Progress?
    func set(_ p: ResumableDownload.Progress) { lock.lock(); _last = p; lock.unlock() }
    var last: ResumableDownload.Progress? { lock.lock(); defer { lock.unlock() }; return _last }
}
