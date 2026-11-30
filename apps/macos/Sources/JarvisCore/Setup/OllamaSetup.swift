import Foundation
#if os(macOS)

/// The inference engine (Ollama) and the default chat model for first-launch setup.
/// - Uses an Ollama that is already running, or one already installed (Ollama.app, Homebrew); otherwise downloads Ollama's official
///   release from GitHub (pinned version, SHA-256 checked, Apple signature and Ollama's Team ID checked) into `<support>/ollama/`.
///   Nothing goes in /Applications and no admin password is needed.
/// - Pulls the model through Ollama's own API (Ollama checks every layer's SHA-256 and resumes a partial download by itself).
/// Every command here is fixed in code; nothing a model writes is ever run.
public enum OllamaSetup {
    public static let defaultModel = "qwen3.5:2b"
    public static let defaultModelTitle = "Qwen3.5 2B"
    /// Download size of `defaultModel` from the Ollama registry manifest (weights 2.01 GB + vision projector 0.67 GB).
    public static let defaultModelBytes: Int64 = 2_683_396_812
    /// qwen3.5 needs this Ollama or newer (`requires` in /api/show).
    public static let minimumVersion = BridgeSetup.Version(0, 19, 0)
    public static let baseURL = URL(string: "http://127.0.0.1:11434")!

    public struct Asset: Sendable { public let version: String, url: URL, sha256: String, bytes: Int64, teamID: String }
    /// Ollama's macOS command-line release (universal binary + its libraries), from the GitHub release's published digest.
    public static let asset = Asset(version: "0.40.19",
                                    url: URL(string: "https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-darwin.tgz")!,
                                    sha256: "c335802128e9ac33fc0599fa9da661c3d44fbe0dc0176bb6a2f4134386205942",
                                    bytes: 189_225_505, teamID: "3MU9H2V9Y9")

    // MARK: Paths

    public static func managedDir(_ supportDir: URL) -> URL { supportDir.appendingPathComponent("ollama") }
    public static func managedBinary(_ supportDir: URL) -> URL { managedDir(supportDir).appendingPathComponent("ollama") }
    public static func downloadsDir(_ supportDir: URL) -> URL { supportDir.appendingPathComponent("downloads") }

    /// Installed Ollama programs, best first (ArjunOS's own copy, then the app, then Homebrew).
    public static func candidateBinaries(supportDir: URL, home: String = NSHomeDirectory()) -> [String] {
        [managedBinary(supportDir).path, "/Applications/Ollama.app/Contents/Resources/ollama", "\(home)/Applications/Ollama.app/Contents/Resources/ollama",
         "/opt/homebrew/bin/ollama", "/usr/local/bin/ollama"]
    }
    public static func installedBinary(supportDir: URL) -> String? {
        candidateBinaries(supportDir: supportDir).first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    // MARK: Versions

    /// "ollama version is 0.40.19", "0.19.0-rc1" or {"version":"0.40.19"} → 0.40.19
    public static func parseVersion(_ text: String) -> BridgeSetup.Version? {
        guard let r = text.range(of: #"(\d+)\.(\d+)\.(\d+)"#, options: .regularExpression) else { return nil }
        let n = text[r].split(separator: ".").compactMap { Int($0) }
        return n.count == 3 ? .init(n[0], n[1], n[2]) : nil
    }

    // MARK: Server API

    private static func session(_ timeout: TimeInterval) -> URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = timeout; c.connectionProxyDictionary = [:]       // loopback only, never through a proxy
        return URLSession(configuration: c)
    }

    /// The running server's version, or nil when nothing answers on 127.0.0.1:11434.
    public static func serverVersion(base: URL = baseURL) async -> BridgeSetup.Version? {
        guard let (data, r) = try? await session(3).data(from: base.appendingPathComponent("api/version")),
              (r as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return parseVersion(String(decoding: data, as: UTF8.self))
    }

    /// Model names the server has (e.g. "qwen3.5:2b"). nil when the server does not answer.
    public static func installedModels(base: URL = baseURL) async -> Set<String>? {
        guard let (data, _) = try? await session(10).data(from: base.appendingPathComponent("api/tags")),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let list = obj["models"] as? [[String: Any]] else { return nil }
        return Set(list.compactMap { ($0["name"] as? String) ?? ($0["model"] as? String) })
    }
    public static func normalized(_ name: String) -> String { name.contains(":") ? name : name + ":latest" }
    public static func has(_ model: String, in names: Set<String>) -> Bool { names.map(normalized).contains(normalized(model)) }

    public struct ModelInfo: Sendable, Equatable { public let requires: BridgeSetup.Version?, capabilities: [String] }
    public static func show(_ model: String, base: URL = baseURL) async throws -> ModelInfo {
        var req = URLRequest(url: base.appendingPathComponent("api/show")); req.httpMethod = "POST"
        req.httpBody = try JSONSerialization.data(withJSONObject: ["model": model])
        let (data, r) = try await session(30).data(for: req)
        guard (r as? HTTPURLResponse)?.statusCode == 200, let o = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw BridgeSetup.SetupError("Ollama does not have \(model).")
        }
        return ModelInfo(requires: (o["requires"] as? String).flatMap(parseVersion), capabilities: o["capabilities"] as? [String] ?? [])
    }

    /// Is this server new enough for the model? nil = yes; else the reason.
    public static func compatibilityProblem(server: BridgeSetup.Version, requires: BridgeSetup.Version?) -> String? {
        let need = max(requires ?? minimumVersion, minimumVersion)
        return server < need ? "Ollama \(server) is too old for this model (it needs \(need) or newer). Update Ollama, or let setup use its own copy." : nil
    }

    /// Loads the model and asks for a few words, proving that inference works end to end. Returns the reply.
    public static func loadTest(_ model: String, base: URL = baseURL) async throws -> String {
        var req = URLRequest(url: base.appendingPathComponent("api/generate")); req.httpMethod = "POST"
        req.httpBody = try JSONSerialization.data(withJSONObject: [
            "model": model, "prompt": "Reply with the single word: ready", "stream": false, "think": false,
            "keep_alive": "2m", "options": ["num_predict": 8, "temperature": 0]] as [String: Any])
        let (data, r) = try await session(240).data(for: req)
        let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        guard (r as? HTTPURLResponse)?.statusCode == 200, let text = o?["response"] as? String else {
            throw BridgeSetup.SetupError("The model did not load: \((o?["error"] as? String) ?? String(decoding: data.prefix(300), as: UTF8.self))")
        }
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { throw BridgeSetup.SetupError("The model loaded but gave an empty answer.") }
        return text
    }

    // MARK: Pull with progress

    public struct PullProgress: Sendable, Equatable {
        public var status: String = ""
        public var completed: Int64 = 0
        public var total: Int64 = 0
        public var fraction: Double { total > 0 ? min(1, Double(completed) / Double(total)) : 0 }
    }

    /// Folds one line of Ollama's streamed pull output into the running totals (per layer, so the bar only moves forward).
    public static func fold(_ line: String, layers: inout [String: (Int64, Int64)], into p: inout PullProgress) throws {
        guard let o = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any] else { return }
        if let e = o["error"] as? String { throw BridgeSetup.SetupError("Ollama could not download the model: \(e)") }
        if let s = o["status"] as? String { p.status = s }
        if let d = o["digest"] as? String, let t = (o["total"] as? NSNumber)?.int64Value, t > 0 {
            let c = (o["completed"] as? NSNumber)?.int64Value ?? layers[d]?.0 ?? 0
            layers[d] = (max(c, layers[d]?.0 ?? 0), t)
            p.completed = layers.values.reduce(0) { $0 + $1.0 }; p.total = layers.values.reduce(0) { $0 + $1.1 }
        }
    }

    /// Downloads the model through Ollama. Cancelling the task pauses it; Ollama keeps the partial layers and the next pull resumes them.
    public static func pull(_ model: String, base: URL = baseURL, onProgress: @escaping @Sendable (PullProgress) -> Void) async throws {
        var req = URLRequest(url: base.appendingPathComponent("api/pull")); req.httpMethod = "POST"
        req.httpBody = try JSONSerialization.data(withJSONObject: ["model": model, "stream": true])
        req.timeoutInterval = 600                                  // between bytes; a slow registry still sends progress lines
        let (bytes, r) = try await session(600).bytes(for: req)
        guard (r as? HTTPURLResponse)?.statusCode == 200 else { throw BridgeSetup.SetupError("Ollama refused the download (HTTP \((r as? HTTPURLResponse)?.statusCode ?? 0)).") }
        var layers: [String: (Int64, Int64)] = [:], p = PullProgress(), last = Date.distantPast
        for try await line in bytes.lines {
            try Task.checkCancellation()
            try fold(line, layers: &layers, into: &p)
            if Date().timeIntervalSince(last) > 0.25 || p.status == "success" { last = Date(); onProgress(p) }
        }
        guard p.status == "success" else { throw BridgeSetup.SetupError("The model download stopped before it finished. Press Resume to continue.") }
    }

    /// `pull` with up to `attempts` tries for network hiccups (each try resumes; Ollama keeps finished layers). Pausing is not retried.
    public static func pullRetrying(_ model: String, attempts: Int = 4, base: URL = baseURL, log: (@Sendable (String) -> Void)? = nil,
                                    onProgress: @escaping @Sendable (PullProgress) -> Void) async throws {
        var delay: UInt64 = 2
        for attempt in 1...attempts {
            do { return try await pull(model, base: base, onProgress: onProgress) }
            catch {
                if Task.isCancelled || (error as? URLError)?.code == .cancelled || attempt == attempts { throw error }
                log?("Download interrupted (\(SetupSupport.describe(error))). Trying again in \(delay) s…")
                try await Task.sleep(nanoseconds: delay * 1_000_000_000); delay *= 3
            }
        }
    }

    // MARK: Installing Ollama

    /// Downloads (resumable), verifies and unpacks Ollama into `<support>/ollama/`. Call only after the user agreed.
    public static func installManaged(supportDir: URL, downloader: ResumableDownload, log: @escaping @Sendable (String) -> Void) async throws -> String {
        if let problem = SetupSupport.spaceProblem(needed: asset.bytes * 3, free: SetupSupport.freeBytes(at: supportDir)) { throw BridgeSetup.SetupError(problem) }
        log("Downloading Ollama \(asset.version) (\(SetupSupport.gb(asset.bytes))) from github.com/ollama/ollama…")
        let file = try await downloader.run()
        log("Checking the SHA-256 checksum…")
        guard try BridgeSetup.sha256Hex(of: file) == asset.sha256 else {
            try? FileManager.default.removeItem(at: file)
            throw BridgeSetup.SetupError("The Ollama download did not match its published checksum, so it was deleted and not used. Press Retry.")
        }
        let staging = supportDir.appendingPathComponent("ollama.new")
        try? FileManager.default.removeItem(at: staging)
        try FileManager.default.createDirectory(at: staging, withIntermediateDirectories: true)
        let t = await BridgeSetup.run("/usr/bin/tar", ["-xzf", file.path, "-C", staging.path], timeout: 300)
        guard t.status == 0 else { throw BridgeSetup.SetupError("Could not unpack Ollama: \(t.output.suffix(300))") }
        let bin = staging.appendingPathComponent("ollama").path
        log("Checking Apple's code signature…")
        try await verifySignature(bin)
        let dest = managedDir(supportDir)
        try? FileManager.default.removeItem(at: dest)
        try FileManager.default.moveItem(at: staging, to: dest)
        try? FileManager.default.removeItem(at: file)
        let v = await BridgeSetup.run(managedBinary(supportDir).path, ["--version"], timeout: 20)
        guard let ver = parseVersion(v.output) else { throw BridgeSetup.SetupError("The downloaded Ollama does not run: \(v.output.suffix(300))") }
        log("Ollama \(ver) installed in Application Support.")
        return managedBinary(supportDir).path
    }

    /// The program must carry a valid Apple signature from Ollama's developer team.
    public static func verifySignature(_ path: String) async throws {
        let ok = await BridgeSetup.run("/usr/bin/codesign", ["--verify", "--strict", path], timeout: 60)
        guard ok.status == 0 else { throw BridgeSetup.SetupError("Ollama's code signature is not valid, so it was not used.\n\(ok.output.suffix(300))") }
        let info = await BridgeSetup.run("/usr/bin/codesign", ["-dv", path], timeout: 60)
        guard info.output.contains("TeamIdentifier=\(asset.teamID)") else { throw BridgeSetup.SetupError("Ollama is not signed by Ollama's developer team, so it was not used.") }
    }
}

/// Runs and stops the Ollama server that ArjunOS started itself (never one the user runs). Its output goes to `<support>/logs/ollama.log`.
public actor ManagedOllama {
    public static let shared = ManagedOllama()
    private var process: Process?

    public var isOwned: Bool { process?.isRunning == true }

    /// Makes sure a server answers on 127.0.0.1:11434. Starts `binary` when nothing answers. Returns the server's version.
    @discardableResult
    public func ensureRunning(binary: String, supportDir: URL, log: (@Sendable (String) -> Void)? = nil) async throws -> BridgeSetup.Version {
        if let v = await OllamaSetup.serverVersion() { return v }
        if process?.isRunning != true {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: binary)
            p.arguments = ["serve"]
            p.environment = ["HOME": NSHomeDirectory(), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "OLLAMA_HOST": "127.0.0.1:11434"]
            let logs = supportDir.appendingPathComponent("logs")
            try? FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true)
            let file = logs.appendingPathComponent("ollama.log")
            if !FileManager.default.fileExists(atPath: file.path) { FileManager.default.createFile(atPath: file.path, contents: nil) }
            let h = try FileHandle(forWritingTo: file); _ = try? h.seekToEnd()
            p.standardOutput = h; p.standardError = h; p.standardInput = FileHandle.nullDevice
            try p.run()
            process = p
            log?("Started Ollama (\(binary.replacingOccurrences(of: NSHomeDirectory(), with: "~"))).")
        }
        for _ in 0..<60 {                                              // up to 30 s for the first start
            if let v = await OllamaSetup.serverVersion() { return v }
            if process?.isRunning != true { break }
            try await Task.sleep(nanoseconds: 500_000_000)
        }
        throw BridgeSetup.SetupError("Ollama did not start. See logs/ollama.log in Application Support/JarvisOS.")
    }

    public func stop() {
        guard let p = process, p.isRunning else { process = nil; return }
        p.terminate(); process = nil
    }
}

/// A download that can be paused and resumed (also across app restarts: the resume data is kept next to the target file).
public final class ResumableDownload: NSObject, URLSessionDownloadDelegate, @unchecked Sendable {
    public struct Progress: Sendable, Equatable { public var received: Int64; public var total: Int64 }
    public let url: URL, target: URL
    private let onProgress: @Sendable (Progress) -> Void
    private var resumeFile: URL { target.appendingPathExtension("resume") }
    private let lock = NSLock()
    private var task: URLSessionDownloadTask?
    private var continuation: CheckedContinuation<URL, Error>?
    private var session: URLSession?

    public init(url: URL, target: URL, onProgress: @escaping @Sendable (Progress) -> Void) {
        self.url = url; self.target = target; self.onProgress = onProgress
    }

    /// Downloads (or resumes) to `target`. Throws URLError(.cancelled) when paused.
    public func run() async throws -> URL {
        if FileManager.default.fileExists(atPath: target.path) { return target }     // finished earlier, not yet verified
        try FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { (c: CheckedContinuation<URL, Error>) in
                lock.lock()
                continuation = c
                let s = URLSession(configuration: .default, delegate: self, delegateQueue: nil)
                session = s
                if let data = try? Data(contentsOf: resumeFile), !data.isEmpty { task = s.downloadTask(withResumeData: data) }
                else { task = s.downloadTask(with: url) }
                let t = task
                lock.unlock()
                t?.resume()
            }
        } onCancel: { self.pause() }
    }

    /// Stops now and keeps what was downloaded so `run()` can continue later.
    public func pause() {
        lock.lock(); let t = task; lock.unlock()
        t?.cancel { [resumeFile] data in if let data { try? data.write(to: resumeFile) } }
    }

    public func urlSession(_ s: URLSession, downloadTask: URLSessionDownloadTask, didWriteData _: Int64, totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        onProgress(Progress(received: totalBytesWritten, total: totalBytesExpectedToWrite))
    }

    public func urlSession(_ s: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        let code = (downloadTask.response as? HTTPURLResponse)?.statusCode ?? 0
        do {
            guard code == 200 else { throw BridgeSetup.SetupError("The download failed (HTTP \(code)).") }
            try? FileManager.default.removeItem(at: target)
            try FileManager.default.moveItem(at: location, to: target)
            try? FileManager.default.removeItem(at: resumeFile)
            finish(.success(target))
        } catch { finish(.failure(error)) }
    }

    public func urlSession(_ s: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error else { return }
        if let data = (error as NSError).userInfo[NSURLSessionDownloadTaskResumeData] as? Data { try? data.write(to: resumeFile) }
        finish(.failure(error))
    }

    private func finish(_ r: Result<URL, Error>) {
        lock.lock(); let c = continuation; continuation = nil; task = nil; let s = session; session = nil; lock.unlock()
        s?.finishTasksAndInvalidate()
        c?.resume(with: r)
    }
}
#endif
