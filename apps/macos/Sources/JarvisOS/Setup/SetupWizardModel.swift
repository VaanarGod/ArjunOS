import SwiftUI
import AppKit
import JarvisCore

/// First-launch setup: permissions → Python + packages → Ollama + the default model → a final check that really runs everything.
/// Progress is saved in `<support>/setup/state.json` (see `SetupState`) after every change, so quitting, a crash or "Finish later"
/// resumes on the same page. Each step re-checks what is really installed and skips what is already done, so it is safe to repeat.
/// Downloads ask first; everything is logged to `<support>/logs/setup.log`.
@MainActor @Observable
final class SetupWizardModel {
    enum Page: Int, CaseIterable {
        case welcome, name, permissions, engine, model, voice, verify, done
        var title: String {
            switch self {
            case .welcome: "Welcome"; case .name: "Name"; case .permissions: "Permissions"; case .engine: "Python"; case .model: "AI model"
            case .voice: "Voice"; case .verify: "Final check"; case .done: "Ready"
            }
        }
    }
    /// The Python + packages step (the `engine` page).
    enum Phase: Equatable {
        case idle, working(String)
        case askPythonDownload            // no Python 3.11+ on this Mac
        case askPackageDownload           // the bundled packages are missing or don't fit this Python
        case ready, failed(String)
    }
    /// The Ollama + model step (the `model` page).
    enum ModelPhase: Equatable {
        case idle, checking(String)
        case askEngineDownload            // no Ollama on this Mac
        case downloadingEngine, pulling
        case paused(String), ready, skipped, failed(String)
    }
    struct Check: Identifiable, Equatable {
        enum State: Equatable { case waiting, running, ok, warn, fail }
        let id: String, title: String
        var state: State = .waiting
        var detail = ""
    }

    static let doneKey = "setupWizardDone"           // kept for older builds; `SetupState` is the source of truth now
    static var hasFinished: Bool { UserDefaults.standard.bool(forKey: doneKey) || (SetupState.load(AppModel.supportDir)?.isFinished ?? false) }

    var page: Page = .welcome { didSet { if page != oldValue { state.page = page.rawValue; persist() } } }
    private(set) var state: SetupState
    var phase: Phase = .idle
    var log: [String] = []
    var permissions: [PermissionItem] = PermissionItem.Kind.allCases.map { PermissionItem(kind: $0) }

    var modelPhase: ModelPhase = .idle
    var engineDownload: ResumableDownload.Progress?
    var pull: OllamaSetup.PullProgress?
    var pullRate: Double = 0                       // bytes per second, smoothed
    var engineDescription: String?                 // "Ollama 0.40.19 (already running)"
    var freeSpace: Int64?
    var checks: [Check] = []
    var nameDraft = ""
    var verifying = false

    // Voice page (logic in SetupVoice.swift)
    enum VoicePhase: Equatable { case idle, loading, downloading, paused, ready, skipped, failed(String) }
    var voicePhase: VoicePhase = .idle
    var voiceItems: [DownloadItem] = []           // the catalog entries the choices need
    var voiceInput = true { didSet { state.voiceInput = voiceInput; persist() } }
    var voiceOutput = true { didSet { state.voiceOutput = voiceOutput; persist() } }
    @ObservationIgnored var voiceTask: Task<Void, Never>?

    @ObservationIgnored private var pythonDownloadAllowed = false
    @ObservationIgnored private var packageDownloadAllowed = false
    @ObservationIgnored private var engineDownloadAllowed = false
    @ObservationIgnored weak var app: AppModel?
    @ObservationIgnored private var task: Task<Void, Never>?
    @ObservationIgnored private var modelTask: Task<Void, Never>?
    @ObservationIgnored private let fileLog: SetupLog
    @ObservationIgnored private var rateSample: (Date, Int64)?

    init(app: AppModel) {
        self.app = app
        fileLog = SetupLog(supportDir: AppModel.supportDir)
        var s = SetupState.load(AppModel.supportDir) ?? SetupState()
        s.settleAfterRelaunch()
        state = s
        page = Page(rawValue: s.page) ?? .welcome
        if s.status(.model) == .paused { modelPhase = .paused(s.message(.model) ?? "Paused.") }
        if s.status(.model) == .skipped { modelPhase = .skipped }
        voiceInput = s.voiceInput ?? true; voiceOutput = s.voiceOutput ?? true
        if s.status(.voice) == .skipped { voicePhase = .skipped }
        if s.status(.voice) == .paused { voicePhase = .paused }
    }

    var supportDir: URL { AppModel.supportDir }
    var logFile: URL { fileLog.url }
    var isWorking: Bool { if case .working = phase { return true }; return false }
    var isModelBusy: Bool {
        switch modelPhase { case .checking, .downloadingEngine, .pulling: true; default: false }
    }
    var busy: Bool { isWorking || isModelBusy || verifying }
    var modelName: String { state.model }
    var stepNumber: Int { page.rawValue + 1 }
    var overallFraction: Double { state.isFinished ? 1 : state.fraction }

    // MARK: State

    func persist() { try? state.save(supportDir) }
    func mark(_ step: SetupState.Step, _ status: SetupState.Status, _ message: String? = nil) {
        state.set(step, status, message); persist()
        fileLog.write("[\(step.rawValue)] \(status.rawValue)\(message.map { ": \($0)" } ?? "")")
    }

    /// Reopened from Settings → Diagnostics: start a fresh record but keep what is installed (every step re-checks and skips).
    func reopen(atStart: Bool) {
        if state.isFinished { state = SetupState(); persist() }
        if case .ready = phase { phase = .idle }
        if case .failed = phase { phase = .idle }
        if modelPhase == .ready { modelPhase = .idle }
        if voicePhase == .ready { voicePhase = .idle }
        checks = []
        page = atStart ? .welcome : .engine
        fileLog.write("Setup opened (\(atStart ? "first launch" : "run again")).")
    }

    func say(_ line: String) {
        log.append(line); if log.count > 300 { log.removeFirst(log.count - 300) }
        fileLog.write(line)
    }
    private nonisolated func logger() -> @Sendable (String) -> Void {
        { [weak self] line in Task { @MainActor in self?.say(line) } }
    }

    func showLogInFinder() { NSWorkspace.shared.activateFileViewerSelecting([fileLog.url]) }

    // MARK: Permissions

    func refreshPermissions() {
        for i in permissions.indices where !permissions[i].kind.isAsync { permissions[i].status = permissions[i].kind.currentStatus() }
        Task { [weak self] in
            for kind in PermissionItem.Kind.allCases where kind.isAsync {
                let s = await kind.refreshedStatus()
                guard let self, let i = self.permissions.firstIndex(where: { $0.kind == kind }) else { return }
                self.permissions[i].status = s
            }
        }
    }

    func request(_ kind: PermissionItem.Kind) {
        let current = permissions.first { $0.kind == kind }?.status ?? .unknown
        Task { [weak self] in
            await kind.request(current: current)
            self?.fileLog.write("Permission asked: \(kind.rawValue)")
            self?.refreshPermissions()
        }
    }

    // MARK: Python and packages

    /// Runs (or re-runs) every step; each one is skipped when it is already done, so this is safe to repeat.
    func runPythonSetup() {
        guard !isWorking else { return }
        task = Task { [weak self] in await self?.performSetup() }
    }
    func allowPythonDownload() { pythonDownloadAllowed = true; phase = .idle; runPythonSetup() }
    func allowPackageDownload() { packageDownloadAllowed = true; phase = .idle; runPythonSetup() }

    private func performSetup() async {
        let support = supportDir, bundled = AppModel.bundledBridgePath, out = logger()
        let venv = BridgeSetup.venvPython(support).path
        mark(.python, .running)
        phase = .working("Checking what's already set up…")
        if let missing = await BridgeSetup.missingModules(python: venv, bundledBridgePath: bundled), missing.isEmpty {
            say("The Python environment is complete.")
            mark(.python, .done); mark(.packages, .done)
            return await finishAndStartBridge(venv)
        }
        // 1. Python: the one inside the app (it matches the bundled packages); dev builds look for one on the Mac
        var base: BridgeSetup.PythonCandidate?
        let standalone = BridgeSetup.standalonePython(support).path
        if let archive = BridgeSetup.bundledPythonArchive(resources: Bundle.main.resourceURL), !FileManager.default.isExecutableFile(atPath: venv) {
            if FileManager.default.isExecutableFile(atPath: standalone), let v = BridgeSetup.parseVersion(await BridgeSetup.run(standalone, ["--version"], timeout: 15).output) {
                base = .init(path: standalone, version: v)
            } else {
                phase = .working("Unpacking Python…")
                do { base = try await BridgeSetup.installBundledPython(archive: archive, supportDir: support, log: out) }
                catch { return fail(.python, error.localizedDescription) }
            }
        } else {
            phase = .working("Looking for Python 3.11 or newer…")
            base = await BridgeSetup.findPython(supportDir: support)
        }
        if let base { say("Found Python \(base.version) at \(base.path.replacingOccurrences(of: NSHomeDirectory(), with: "~"))") }
        if base == nil && !FileManager.default.isExecutableFile(atPath: venv) {
            guard pythonDownloadAllowed else { say("No Python 3.11 or newer on this Mac."); mark(.python, .paused, "Waiting for permission to download Python."); phase = .askPythonDownload; return }
            if let p = SetupSupport.spaceProblem(needed: Int64(BridgeSetup.standaloneAsset().bytes) * 4, free: SetupSupport.freeBytes(at: support)) { return fail(.python, p) }
            phase = .working("Downloading Python…")
            do { base = try await BridgeSetup.installStandalonePython(supportDir: support, log: out) }
            catch { return fail(.python, SetupSupport.describe(error)) }
        }
        // 2. The environment in Application Support (an existing working one is kept, so nothing is duplicated)
        if let base {
            phase = .working("Creating the Python environment…")
            do { try await BridgeSetup.ensureVenv(base: base, supportDir: support, log: out) }
            catch { return fail(.python, error.localizedDescription) }
        }
        mark(.python, .done)
        // 3. Packages: the copy inside the app first, then PyPI (asks first)
        mark(.packages, .running)
        var missing = await BridgeSetup.missingModules(python: venv, bundledBridgePath: bundled) ?? BridgeSetup.requiredModules
        if missing.contains(where: { $0 != "jarvis_bridge" }) {
            phase = .working("Installing packages…")
            var ok = false
            if let wheels = Bundle.main.resourceURL?.appendingPathComponent("wheels") {
                ok = await BridgeSetup.installFromBundledWheels(wheels: wheels, supportDir: support, log: out)
            }
            if !ok {
                guard packageDownloadAllowed else { mark(.packages, .paused, "Waiting for permission to download packages."); phase = .askPackageDownload; return }
                phase = .working("Downloading packages…")
                do { try await BridgeSetup.installFromPyPI(supportDir: support, log: out) }
                catch { return fail(.packages, SetupSupport.describe(error)) }
            }
            missing = await BridgeSetup.missingModules(python: venv, bundledBridgePath: bundled) ?? missing
        }
        // 4. Check
        if missing == ["jarvis_bridge"] && bundled.map({ !FileManager.default.fileExists(atPath: $0) }) ?? true {
            return fail(.packages, "This is a development build without the bridge inside it. Run scripts/setup.sh from the jarvis-os folder once, then press Try again.")
        }
        guard missing.isEmpty else { return fail(.packages, "These still don't load: \(missing.joined(separator: ", ")).") }
        say("All packages load.")
        mark(.packages, .done)
        await finishAndStartBridge(venv)
    }

    private func finishAndStartBridge(_ venv: String) async {
        guard let app else { return }
        if app.pythonPath != venv { app.pythonPath = venv; app.saveSettings() }
        if case .running = app.bridgeState, app.client != nil { say("The bridge is running."); phase = .ready; return }
        phase = .working("Starting the bridge…")
        await app.restartBridge()
        switch app.bridgeState {
        case .running: say("The bridge is running."); phase = .ready
        case .failed(let m): fail(.packages, "Python is ready, but the bridge did not start:\n\(m)")
        default: fail(.packages, "The bridge did not start.")
        }
    }

    private func fail(_ step: SetupState.Step, _ message: String) { say(message); mark(step, .failed, message); phase = .failed(message) }

    // MARK: Ollama and the model

    func runModelSetup() {
        guard !isModelBusy else { return }
        modelTask = Task { [weak self] in await self?.performModelSetup() }
    }
    func allowEngineDownload() { engineDownloadAllowed = true; runModelSetup() }
    /// Pause keeps everything downloaded so far (Ollama keeps partial layers; the Ollama archive keeps resume data).
    func pauseModel() {
        modelTask?.cancel()
        modelPhase = .paused("Paused. Press Resume to continue where it stopped.")
        mark(.model, .paused, "Paused by you.")
    }
    func skipModel() {
        modelTask?.cancel()
        modelPhase = .skipped; mark(.engine, state.status(.engine) == .done ? .done : .skipped); mark(.model, .skipped, "Skipped; choose a model later.")
        say("Skipped the model download. You can pick or download a model later in the model menu or Settings → Models.")
    }

    private func modelFail(_ step: SetupState.Step, _ message: String) { say(message); mark(step, .failed, message); modelPhase = .failed(message) }

    private func performModelSetup() async {
        let support = supportDir, model = state.model, out = logger()
        freeSpace = SetupSupport.freeBytes(at: support)
        // 1. The inference engine: a running Ollama, an installed one, or ArjunOS's own copy (download asks first)
        mark(.engine, .running)
        modelPhase = .checking("Looking for Ollama…")
        var version = await OllamaSetup.serverVersion()
        if let version { engineDescription = "Ollama \(version) (already running)" }
        else if let bin = OllamaSetup.installedBinary(supportDir: support) {
            modelPhase = .checking("Starting Ollama…")
            do { version = try await ManagedOllama.shared.ensureRunning(binary: bin, supportDir: support, log: out) }
            catch { return modelFail(.engine, SetupSupport.describe(error)) }
            engineDescription = "Ollama \(version!) (\(bin.hasPrefix(support.path) ? "\(AppName.current)'s copy" : "installed on this Mac"))"
        } else {
            let resuming = FileManager.default.fileExists(atPath: OllamaSetup.downloadsDir(support).appendingPathComponent("ollama-darwin.tgz.resume").path)
            guard engineDownloadAllowed || resuming else {
                say("Ollama is not installed on this Mac."); mark(.engine, .paused, "Waiting for permission to download Ollama.")
                modelPhase = .askEngineDownload; return
            }
            modelPhase = .downloadingEngine
            let dl = ResumableDownload(url: OllamaSetup.asset.url, target: OllamaSetup.downloadsDir(support).appendingPathComponent("ollama-darwin.tgz")) { [weak self] p in
                Task { @MainActor in self?.engineDownload = p }
            }
            do {
                let bin = try await OllamaSetup.installManaged(supportDir: support, downloader: dl, log: out)
                version = try await ManagedOllama.shared.ensureRunning(binary: bin, supportDir: support, log: out)
                engineDescription = "Ollama \(version!) (\(AppName.current)'s copy)"
            } catch {
                if Task.isCancelled || (error as? URLError)?.code == .cancelled { mark(.engine, .paused, "Download paused."); return }
                return modelFail(.engine, SetupSupport.describe(error))
            }
        }
        guard let version else { return modelFail(.engine, "Ollama did not answer.") }
        if let p = OllamaSetup.compatibilityProblem(server: version, requires: nil) { return modelFail(.engine, p) }
        say("Using \(engineDescription ?? "Ollama").")
        mark(.engine, .done)
        // 2. The model, through Ollama (it verifies each layer and resumes partial downloads)
        mark(.model, .running)
        modelPhase = .checking("Checking for \(model)…")
        let have = await OllamaSetup.installedModels() ?? []
        if !OllamaSetup.has(model, in: have) {
            if let p = SetupSupport.spaceProblem(needed: OllamaSetup.defaultModelBytes, free: freeSpace) { return modelFail(.model, p) }
            say("Downloading \(model) (\(SetupSupport.gb(OllamaSetup.defaultModelBytes))) from the Ollama library…")
            modelPhase = .pulling; rateSample = nil; pullRate = 0
            do {
                try await OllamaSetup.pullRetrying(model, log: out) { [weak self] p in Task { @MainActor in self?.updatePull(p) } }
            } catch {
                if Task.isCancelled || (error as? URLError)?.code == .cancelled { return }      // paused
                return modelFail(.model, SetupSupport.describe(error))
            }
            say("Downloaded \(model).")
        } else { say("\(model) is already downloaded.") }
        // 3. Compatibility with this Ollama
        do {
            let info = try await OllamaSetup.show(model)
            if let p = OllamaSetup.compatibilityProblem(server: version, requires: info.requires) { return modelFail(.model, p) }
            guard info.capabilities.contains("completion") else { return modelFail(.model, "\(model) can't be used for chat.") }
        } catch { return modelFail(.model, SetupSupport.describe(error)) }
        mark(.model, .done)
        modelPhase = .ready
        say("\(model) is ready. Stored in Ollama's model folder (~/.ollama/models).")
        await app?.rescan()
    }

    private func updatePull(_ p: OllamaSetup.PullProgress) {
        pull = p
        let now = Date()
        if let (t, b) = rateSample, now.timeIntervalSince(t) >= 1 {
            let r = Double(p.completed - b) / now.timeIntervalSince(t)
            if r >= 0 { pullRate = pullRate == 0 ? r : pullRate * 0.7 + r * 0.3 }
            rateSample = (now, p.completed)
        } else if rateSample == nil { rateSample = (now, p.completed) }
    }

    var pullETA: String? {
        guard let p = pull, p.total > 0, pullRate > 1 else { return nil }
        let s = Int(Double(p.total - p.completed) / pullRate)
        return s >= 60 ? "about \(s / 60) min left" : "less than a minute left"
    }

    // MARK: Final check

    func runVerification() {
        guard !verifying else { return }
        verifying = true
        mark(.verify, .running)
        checks = [Check(id: "python", title: "Python and the virtual environment"), Check(id: "packages", title: "Required packages"),
                  Check(id: "bridge", title: "The ArjunOS bridge (local service)"), Check(id: "engine", title: "Inference engine (Ollama)"),
                  Check(id: "model", title: "\(OllamaSetup.defaultModelTitle) is downloaded"), Check(id: "load", title: "The model loads and answers"),
                  Check(id: "connect", title: "The bridge sees the model"), Check(id: "voice", title: "Voice"),
                  Check(id: "permissions", title: "Permissions")]
        task = Task { [weak self] in await self?.performVerification() }
    }

    private func set(_ id: String, _ s: Check.State, _ detail: String = "") {
        guard let i = checks.firstIndex(where: { $0.id == id }) else { return }
        checks[i].state = s; checks[i].detail = detail
        if s != .running { fileLog.write("check \(id): \(s) \(detail)") }
    }

    var verificationPassed: Bool { !checks.isEmpty && !verifying && !checks.contains { $0.state == .fail } }

    private func performVerification() async {
        defer { verifying = false }
        let support = supportDir, venv = BridgeSetup.venvPython(support).path, model = state.model
        let modelSkipped = state.status(.model) == .skipped
        set("python", .running)
        let v = await BridgeSetup.run(venv, ["-c", "import sys; print(sys.prefix != sys.base_prefix, sys.version.split()[0])"], timeout: 30)
        if v.status == 0, v.output.contains("True") { set("python", .ok, "Python \(v.output.split(separator: " ").last.map { String($0).trimmingCharacters(in: .whitespacesAndNewlines) } ?? "") in Application Support/JarvisOS/venv") }
        else { set("python", .fail, "The environment's Python does not run. Go back to the Python step and press Try again.") }

        set("packages", .running)
        let missing = await BridgeSetup.missingModules(python: venv, bundledBridgePath: AppModel.bundledBridgePath)
        if missing == [] { set("packages", .ok, "\(BridgeSetup.requiredModules.count + 1) packages import") }
        else { set("packages", .fail, missing.map { "Missing: \($0.joined(separator: ", "))" } ?? "Could not check.") }

        set("bridge", .running)
        if let app {
            if case .running = app.bridgeState, app.client != nil {} else { await app.restartBridge() }
            if case .running = app.bridgeState, let c = app.client, (try? await c.health()) != nil { set("bridge", .ok, "Running on this Mac (loopback only)") }
            else if case .failed(let m) = app.bridgeState { set("bridge", .fail, m) }
            else { set("bridge", .fail, "The bridge did not start.") }
        }

        set("engine", .running)
        var server = await OllamaSetup.serverVersion()
        if server == nil, let bin = OllamaSetup.installedBinary(supportDir: support) { server = try? await ManagedOllama.shared.ensureRunning(binary: bin, supportDir: support) }
        if let server {
            if let p = OllamaSetup.compatibilityProblem(server: server, requires: nil) { set("engine", .fail, p) } else { set("engine", .ok, "Ollama \(server) is running") }
        } else { set("engine", modelSkipped ? .warn : .fail, modelSkipped ? "Not set up (you skipped this step)." : "Ollama is not running. Go back to the AI model step.") }

        set("model", .running)
        let names = server == nil ? nil : await OllamaSetup.installedModels()
        let present = names.map { OllamaSetup.has(model, in: $0) } ?? false
        if present { set("model", .ok, "\(model), in ~/.ollama/models") }
        else if modelSkipped { set("model", .warn, "Skipped. Pick or download a model later from the model menu.") }
        else { set("model", .fail, "\(model) is not downloaded yet.") }

        set("load", .running)
        if present {
            do { let reply = try await OllamaSetup.loadTest(model); set("load", .ok, "It answered: \"\(reply.trimmingCharacters(in: .whitespacesAndNewlines).prefix(40))\"") }
            catch { set("load", .fail, SetupSupport.describe(error)) }
        } else { set("load", modelSkipped ? .warn : .fail, modelSkipped ? "Skipped." : "Needs the model first.") }

        set("connect", .running)
        if let app, present {
            await app.rescan()
            if app.chatModels.contains(where: { $0.modelID.map { OllamaSetup.normalized($0) } == OllamaSetup.normalized(model) }) {
                set("connect", .ok, "\(model) shows in the model menu")
            } else { set("connect", .warn, "Not listed yet; it appears within a few seconds of Ollama starting.") }
        } else { set("connect", .warn, "Skipped.") }

        set("voice", .running)
        let (vs, vd) = await voiceCheck()
        set("voice", vs, vd)

        set("permissions", .running)
        refreshPermissions()
        try? await Task.sleep(nanoseconds: 3_000_000_000)                      // the asynchronous ones (local network) answer
        let granted = permissions.filter { $0.status == .granted }.map(\.kind.title)
        let off = permissions.filter { $0.status != .granted }.map(\.kind.title)
        set("permissions", off.isEmpty ? .ok : .warn,
            off.isEmpty ? "All allowed" : "Allowed: \(granted.isEmpty ? "none" : granted.joined(separator: ", ")). Not allowed (optional): \(off.joined(separator: ", ")).")

        mark(.verify, verificationPassed ? .done : .failed, verificationPassed ? nil : "Some checks failed.")
    }

    // MARK: Done

    /// Marks setup finished and makes the downloaded model the default when the person has not picked one.
    func complete() {
        state.finishedAt = Date(); state.page = Page.done.rawValue; persist()
        UserDefaults.standard.set(true, forKey: Self.doneKey)
        fileLog.write("Setup finished.")
        if let app, UserDefaults.standard.string(forKey: "lastModelKey") == nil,
           let m = app.chatModels.first(where: { $0.modelID.map { OllamaSetup.normalized($0) } == OllamaSetup.normalized(state.model) }),
           let id = m.modelID { app.selectModel("\(m.endpoint)|\(id)") }
        page = .done
    }

    /// "Finish later": progress stays saved; the wizard opens on this page next launch.
    func later() {
        persist(); fileLog.write("Setup put off on page \(page.title).")
        app?.showSetupWizard = false
    }

    func close() { app?.showSetupWizard = false }
}
