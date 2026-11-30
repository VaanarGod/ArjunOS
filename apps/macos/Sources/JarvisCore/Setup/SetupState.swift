import Foundation
#if os(macOS)

/// What the first-launch setup has done so far, kept in `<support>/setup/state.json` so an interrupted setup resumes where it stopped
/// (after a quit, a crash or a restart). It records progress only: every launch re-checks the real installation (`SetupLaunch.decide`)
/// instead of trusting a saved "done" flag.
public struct SetupState: Codable, Equatable, Sendable {
    public enum Step: String, Codable, CaseIterable, Sendable {
        case python, packages, engine, model, voice, verify
        public var title: String {
            switch self {
            case .python: "Python"; case .packages: "Packages"; case .engine: "Inference engine (Ollama)"
            case .model: "AI model"; case .voice: "Voice"; case .verify: "Final check"
            }
        }
    }
    public enum Status: String, Codable, Sendable { case pending, running, paused, done, failed, skipped }
    public struct Record: Codable, Equatable, Sendable {
        public var status: Status
        public var message: String?
        public var updatedAt: Date
        public init(status: Status, message: String? = nil, updatedAt: Date = Date()) { self.status = status; self.message = message; self.updatedAt = updatedAt }
    }

    public var schema = 1
    public var startedAt: Date
    public var finishedAt: Date?
    /// The wizard page to reopen on (`SetupWizardModel.Page.rawValue`).
    public var page: Int = 0
    /// The chat model the setup downloads (Ollama name).
    public var model: String = OllamaSetup.defaultModel
    public var steps: [String: Record] = [:]
    /// Voice choices on the Voice page (nil = not chosen yet; optional so older files still load).
    public var voiceInput: Bool?
    public var voiceOutput: Bool?

    public init(startedAt: Date = Date()) { self.startedAt = startedAt }

    public var isFinished: Bool { finishedAt != nil }
    public func status(_ s: Step) -> Status { steps[s.rawValue]?.status ?? .pending }
    public func message(_ s: Step) -> String? { steps[s.rawValue]?.message }
    public mutating func set(_ s: Step, _ status: Status, _ message: String? = nil) {
        steps[s.rawValue] = Record(status: status, message: message)
    }
    /// A step left "running" by a quit or crash is really paused: nothing is running it any more.
    public mutating func settleAfterRelaunch() {
        for (k, r) in steps where r.status == .running { steps[k] = Record(status: .paused, message: "Interrupted. Resume to continue.") }
    }
    /// Overall progress 0…1 for the progress bar (done and skipped steps count).
    public var fraction: Double {
        let n = Step.allCases.filter { [.done, .skipped].contains(status($0)) }.count
        return Double(n) / Double(Step.allCases.count)
    }

    // MARK: Files

    public static func directory(_ supportDir: URL) -> URL { supportDir.appendingPathComponent("setup") }
    public static func file(_ supportDir: URL) -> URL { directory(supportDir).appendingPathComponent("state.json") }

    /// nil when there is no saved state (or it can't be read, which is treated as a fresh start).
    public static func load(_ supportDir: URL) -> SetupState? {
        guard let data = try? Data(contentsOf: file(supportDir)) else { return nil }
        let d = JSONDecoder(); d.dateDecodingStrategy = .iso8601
        return try? d.decode(SetupState.self, from: data)
    }

    /// Written to a temporary file and moved into place, so a crash mid-write never leaves half a file.
    public func save(_ supportDir: URL) throws {
        let e = JSONEncoder(); e.dateEncodingStrategy = .iso8601; e.outputFormatting = [.prettyPrinted, .sortedKeys]
        try FileManager.default.createDirectory(at: Self.directory(supportDir), withIntermediateDirectories: true)
        try e.encode(self).write(to: Self.file(supportDir), options: .atomic)
    }

    public static func remove(_ supportDir: URL) { try? FileManager.default.removeItem(at: file(supportDir)) }
}

/// Whether to show the setup wizard on launch. Pure, so it is unit-tested.
public enum SetupLaunch {
    public enum Decision: Equatable, Sendable { case launch, fresh, resume }

    /// - state: the saved progress, if any.
    /// - legacyDone: the old `setupWizardDone` default (set by earlier versions of the wizard).
    /// - bridgePythonExists: the Python the bridge will start with exists.
    /// - usesSetupPython: that Python is the setup's own venv (a developer pointing at another Python is left alone).
    public static func decide(state: SetupState?, legacyDone: Bool, bridgePythonExists: Bool, usesSetupPython: Bool) -> Decision {
        let everDone = legacyDone || state?.isFinished == true
        if let state, !state.isFinished { return .resume }                       // interrupted: pick up where it stopped
        if bridgePythonExists { return .launch }                                 // installed (by setup or scripts/setup.sh); a failed start reopens setup
        if !everDone { return .fresh }                                           // new Mac or new macOS user account
        return usesSetupPython ? .resume : .launch                               // finished once, but the environment is gone
    }
}

/// Plain-text setup log at `<support>/logs/setup.log` (kept for troubleshooting; the previous one is kept as setup.1.log past 2 MB).
public final class SetupLog: @unchecked Sendable {
    public let url: URL
    private let lock = NSLock()
    private let stamp: ISO8601DateFormatter = { let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime]; return f }()

    public init(supportDir: URL) {
        let dir = supportDir.appendingPathComponent("logs")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        url = dir.appendingPathComponent("setup.log")
        let size = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? 0
        if size > 2_000_000 {
            let old = dir.appendingPathComponent("setup.1.log")
            try? FileManager.default.removeItem(at: old); try? FileManager.default.moveItem(at: url, to: old)
        }
    }

    public func write(_ line: String) {
        let text = "\(stamp.string(from: Date())) \(line.replacingOccurrences(of: NSHomeDirectory(), with: "~"))\n"
        lock.lock(); defer { lock.unlock() }
        guard let data = text.data(using: .utf8) else { return }
        if let h = try? FileHandle(forWritingTo: url) { defer { try? h.close() }; _ = try? h.seekToEnd(); try? h.write(contentsOf: data) }
        else { try? data.write(to: url) }
    }
}

/// Free space and plain-language error messages shared by the setup steps.
public enum SetupSupport {
    /// Bytes free for app data on the volume holding `url` (what Finder shows as available).
    public static func freeBytes(at url: URL) -> Int64? {
        var u = url
        while !FileManager.default.fileExists(atPath: u.path) && u.path != "/" { u = u.deletingLastPathComponent() }
        let v = try? u.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey, .volumeAvailableCapacityKey])
        if let n = v?.volumeAvailableCapacityForImportantUsage, n > 0 { return n }
        return v?.volumeAvailableCapacity.map(Int64.init)
    }

    /// nil when `needed` bytes (plus 1 GB headroom) fit; else a message saying how much space to free.
    public static func spaceProblem(needed: Int64, free: Int64?) -> String? {
        guard let free else { return nil }
        let want = needed + 1_000_000_000
        guard free < want else { return nil }
        return "Not enough free disk space: this needs about \(gb(want)) and \(gb(free)) is free. Free up \(gb(want - free)) and press Retry."
    }

    public static func gb(_ bytes: Int64) -> String {
        bytes >= 1_000_000_000 ? String(format: "%.1f GB", Double(bytes) / 1e9) : String(format: "%.0f MB", Double(bytes) / 1e6)
    }

    /// Turns network errors into something a person can act on.
    public static func describe(_ error: Error) -> String {
        if let u = error as? URLError {
            switch u.code {
            case .notConnectedToInternet: return "This Mac is offline. Connect to the internet and press Retry."
            case .networkConnectionLost: return "The connection dropped. Press Retry to continue where it stopped."
            case .timedOut: return "The server took too long to answer. Press Retry."
            case .cannotFindHost, .dnsLookupFailed: return "Could not reach \(u.failingURL?.host ?? "the server"). Check the connection and press Retry."
            case .cannotConnectToHost: return "Could not connect to \(u.failingURL?.host ?? "the server"). Press Retry."
            case .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate:
                return "The secure connection to \(u.failingURL?.host ?? "the server") failed, so nothing was downloaded."
            case .cancelled: return "Paused."
            default: return "Network error: \(u.localizedDescription)"
            }
        }
        if let e = error as? BridgeSetup.SetupError { return e.message }
        return error.localizedDescription
    }
}
#endif
