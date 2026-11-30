import Foundation
#if os(macOS)   // the bridge's Python environment only exists on the Mac
import CryptoKit

/// Everything the first-run setup needs to give the bridge a working Python, without the source folder or a terminal:
/// unpack the Python bundled in the .app (dev builds: find a Python 3.11+, or fetch the same pinned one after consent), make `<support>/venv`, install the bridge's
/// packages (from wheels bundled in the .app when present, else from PyPI after consent) and check they import.
/// It only ever writes inside the app-support folder it is given.
public enum BridgeSetup {
    /// Mirrors `[project].dependencies` in services/python/pyproject.toml (a test keeps them in sync).
    public static let requiredPackages = ["httpx>=0.27", "fastapi>=0.110", "uvicorn>=0.30", "pypdf>=4.0", "psutil>=5.9", "pillow>=10.1", "jsonschema>=4.18"]
    /// What has to import for the bridge to start (the import names of `requiredPackages`).
    public static let requiredModules = ["httpx", "fastapi", "uvicorn", "pypdf", "psutil", "PIL", "jsonschema"]

    // MARK: Versions

    public struct Version: Comparable, Sendable, CustomStringConvertible {
        public let major: Int, minor: Int, patch: Int
        public init(_ major: Int, _ minor: Int, _ patch: Int = 0) { self.major = major; self.minor = minor; self.patch = patch }
        public static func < (a: Version, b: Version) -> Bool { (a.major, a.minor, a.patch) < (b.major, b.minor, b.patch) }
        public var description: String { "\(major).\(minor).\(patch)" }
    }
    public static let minimumVersion = Version(3, 11)

    /// Parses `python3 --version` output such as "Python 3.12.4" or "Python 3.13.0rc1".
    public static func parseVersion(_ output: String) -> Version? {
        guard let r = output.range(of: #"Python\s+(\d+)\.(\d+)(?:\.(\d+))?"#, options: .regularExpression) else { return nil }
        let nums = output[r].dropFirst("Python".count).trimmingCharacters(in: .whitespaces)
            .split(separator: ".").map { Int($0.prefix { $0.isNumber }) ?? 0 }
        guard nums.count >= 2 else { return nil }
        return Version(nums[0], nums[1], nums.count > 2 ? nums[2] : 0)
    }

    public struct PythonCandidate: Sendable, Equatable {
        public let path: String
        public let version: Version
        public init(path: String, version: Version) { self.path = path; self.version = version }
        public static func == (a: Self, b: Self) -> Bool { a.path == b.path }
    }

    // MARK: Paths

    public static func venvPython(_ supportDir: URL) -> URL { supportDir.appendingPathComponent("venv/bin/python3") }
    /// Where a downloaded standalone Python lives (the archive unpacks into `python/`).
    public static func standaloneRoot(_ supportDir: URL) -> URL { supportDir.appendingPathComponent("python-standalone") }
    public static func standalonePython(_ supportDir: URL) -> URL { standaloneRoot(supportDir).appendingPathComponent("python/bin/python3") }

    /// Places a Python 3.11+ usually lives on a Mac, best first. `/usr/bin/python3` is left out unless the Command Line
    /// Tools are installed: on a bare Mac that stub pops up an "install developer tools" dialog instead of running.
    public static func candidatePaths(home: String, supportDir: URL, fileExists: (String) -> Bool = { FileManager.default.fileExists(atPath: $0) }) -> [String] {
        let minors = (11...15).reversed()
        var out = [standalonePython(supportDir).path]
        for prefix in ["/opt/homebrew/bin", "/usr/local/bin"] {
            out += minors.map { "\(prefix)/python3.\($0)" }; out.append("\(prefix)/python3")
        }
        out += minors.map { "/Library/Frameworks/Python.framework/Versions/3.\($0)/bin/python3" }
        out += minors.map { "\(home)/.local/bin/python3.\($0)" }
        out += ["\(home)/.pyenv/shims/python3"]
        if fileExists("/Library/Developer/CommandLineTools/usr/bin/python3") || fileExists("/Applications/Xcode.app") { out.append("/usr/bin/python3") }
        var seen = Set<String>()
        return out.filter { seen.insert($0).inserted }
    }

    /// The newest usable Python among `candidatePaths` (the downloaded standalone one wins when present).
    public static func findPython(supportDir: URL, home: String = NSHomeDirectory()) async -> PythonCandidate? {
        var best: PythonCandidate?
        for path in candidatePaths(home: home, supportDir: supportDir) where FileManager.default.isExecutableFile(atPath: path) {
            let r = await run(path, ["--version"], timeout: 10)
            guard r.status == 0, let v = parseVersion(r.output), v >= minimumVersion else { continue }
            let c = PythonCandidate(path: path, version: v)
            if path == standalonePython(supportDir).path { return c }
            if best == nil || v > best!.version { best = c }
        }
        return best
    }

    // MARK: Standalone Python (python-build-standalone, pinned; checked by SHA-256 before it is unpacked)

    public struct StandaloneAsset: Sendable {
        public let url: URL, sha256: String, bytes: Int
    }
    public static let standaloneVersion = "3.12.16"
    public static func standaloneAsset(arm64: Bool = isAppleSilicon) -> StandaloneAsset {
        let base = "https://github.com/astral-sh/python-build-standalone/releases/download/20261124/"
        return arm64
            ? StandaloneAsset(url: URL(string: base + "cpython-3.12.16%2B20261124-aarch64-apple-darwin-install_only_stripped.tar.gz")!,
                              sha256: "9d6d9d0d85feda3f9cb4eb3e048f0fed21ed280feda087927eaa4fbc7124826f", bytes: 25_270_084)
            : StandaloneAsset(url: URL(string: base + "cpython-3.12.16%2B20261124-x86_64-apple-darwin-install_only_stripped.tar.gz")!,
                              sha256: "6d7ef4efa1adf65f312e6e865040ce03ef8a4bd7e1b45415193295c9ffc0dbdd", bytes: 25_002_314)
    }
    public static var isAppleSilicon: Bool {
        #if arch(arm64)
        return true
        #else
        return false
        #endif
    }

    public static func sha256Hex(of file: URL) throws -> String {
        let h = FileHandle(forReadingAtPath: file.path)
        guard let h else { throw SetupError("Could not read the downloaded file.") }
        defer { try? h.close() }
        var hasher = SHA256()
        while let chunk = try h.read(upToCount: 1 << 20), !chunk.isEmpty { hasher.update(data: chunk) }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    /// The file name the release (and the copy bundled in the .app) uses for this Mac's architecture.
    public static func standaloneFileName(arm64: Bool = isAppleSilicon) -> String {
        standaloneAsset(arm64: arm64).url.lastPathComponent.removingPercentEncoding ?? ""
    }

    /// The Python archive scripts/package.sh puts inside the .app, when it is there.
    public static func bundledPythonArchive(resources: URL?) -> URL? {
        guard let f = resources?.appendingPathComponent("python").appendingPathComponent(standaloneFileName()),
              FileManager.default.fileExists(atPath: f.path) else { return nil }
        return f
    }

    /// Unpacks the Python that ships inside the app (no internet). Checked against the pinned checksum first.
    public static func installBundledPython(archive: URL, supportDir: URL, log: @escaping @Sendable (String) -> Void) async throws -> PythonCandidate {
        log("Unpacking Python \(standaloneVersion) from inside the app (no internet needed)…")
        return try await unpackStandalone(archive: archive, supportDir: supportDir, log: log)
    }

    /// Downloads, verifies and unpacks the standalone Python into `standaloneRoot`. Call only after the user agreed.
    /// (Only used when the app has no bundled Python, e.g. a development build.)
    public static func installStandalonePython(supportDir: URL, log: @escaping @Sendable (String) -> Void) async throws -> PythonCandidate {
        let asset = standaloneAsset()
        log("Downloading Python \(standaloneVersion) (\(asset.bytes / 1_000_000) MB) from \(asset.url.host ?? "github.com")…")
        let (tmp, response) = try await URLSession.shared.download(from: asset.url)
        defer { try? FileManager.default.removeItem(at: tmp) }
        if let http = response as? HTTPURLResponse, http.statusCode != 200 { throw SetupError("The Python download failed (HTTP \(http.statusCode)).") }
        return try await unpackStandalone(archive: tmp, supportDir: supportDir, log: log)
    }

    private static func unpackStandalone(archive: URL, supportDir: URL, log: @escaping @Sendable (String) -> Void) async throws -> PythonCandidate {
        guard try sha256Hex(of: archive) == standaloneAsset().sha256 else { throw SetupError("The Python archive did not match its checksum, so it was not used.") }
        log("Checksum OK. Unpacking…")
        let root = standaloneRoot(supportDir)
        try? FileManager.default.removeItem(at: root)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let r = await run("/usr/bin/tar", ["-xzf", archive.path, "-C", root.path], timeout: 300)
        guard r.status == 0 else { throw SetupError("Could not unpack Python: \(r.output.suffix(300))") }
        let py = standalonePython(supportDir).path
        let v = await run(py, ["--version"], timeout: 20)
        guard v.status == 0, let ver = parseVersion(v.output) else { throw SetupError("The unpacked Python does not run: \(v.output.suffix(300))") }
        log("Python \(ver) ready.")
        return PythonCandidate(path: py, version: ver)
    }

    // MARK: venv and packages

    /// Makes `<support>/venv` from `base`. An existing venv whose Python still runs is kept (it may hold a dev install).
    public static func ensureVenv(base: PythonCandidate, supportDir: URL, log: @escaping @Sendable (String) -> Void) async throws {
        let py = venvPython(supportDir).path
        if FileManager.default.isExecutableFile(atPath: py), await run(py, ["--version"], timeout: 15).status == 0 {
            log("Keeping the existing Python environment."); return
        }
        log("Creating the Python environment with Python \(base.version)…")
        try FileManager.default.createDirectory(at: supportDir, withIntermediateDirectories: true)
        let r = await run(base.path, ["-m", "venv", "--clear", supportDir.appendingPathComponent("venv").path], timeout: 300, onLine: log)
        guard r.status == 0, FileManager.default.isExecutableFile(atPath: py) else { throw SetupError("Could not create the Python environment.\n\(r.output.suffix(400))") }
    }

    /// Installs only from the wheels bundled in the .app. Returns false (not an error) when they do not fit this Python.
    public static func installFromBundledWheels(wheels: URL, supportDir: URL, log: @escaping @Sendable (String) -> Void) async -> Bool {
        guard FileManager.default.fileExists(atPath: wheels.path) else { return false }
        log("Installing packages from the copy inside the app (no internet needed)…")
        let r = await pip(["--no-index", "--find-links", wheels.path] + requiredPackages, supportDir: supportDir, log: log)
        if r.status != 0 { log("The bundled packages don't fit this Python.") }
        return r.status == 0
    }

    /// Installs from PyPI. Call only after the user agreed to the download.
    public static func installFromPyPI(supportDir: URL, log: @escaping @Sendable (String) -> Void) async throws {
        log("Downloading packages from PyPI (pypi.org)…")
        let r = await pip(requiredPackages, supportDir: supportDir, log: log)
        guard r.status == 0 else { throw SetupError("Installing packages failed.\n\(r.output.suffix(600))") }
    }

    private static func pip(_ args: [String], supportDir: URL, log: @escaping @Sendable (String) -> Void) async -> RunResult {
        await run(venvPython(supportDir).path, ["-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--quiet", "--upgrade-strategy", "only-if-needed"] + args,
                  timeout: 900, onLine: log)
    }

    /// Which required modules (and `jarvis_bridge`, from `bundledBridgePath` when given) fail to import. Empty means ready.
    public static func missingModules(python: String, bundledBridgePath: String?) async -> [String]? {
        guard FileManager.default.isExecutableFile(atPath: python) else { return nil }
        let mods = requiredModules + ["jarvis_bridge"]
        let code = "import importlib\nmissing=[]\nfor m in [\(mods.map { "'\($0)'" }.joined(separator: ","))]:\n    try: importlib.import_module(m)\n    except Exception: missing.append(m)\nprint('MISSING:' + ','.join(missing))"
        var env: [String: String] = [:]
        if let b = bundledBridgePath, FileManager.default.fileExists(atPath: b) { env["PYTHONPATH"] = b }
        let r = await run(python, ["-c", code], env: env, timeout: 60)
        guard let line = r.output.split(separator: "\n").last(where: { $0.hasPrefix("MISSING:") }) else { return nil }
        return line.dropFirst("MISSING:".count).split(separator: ",").map(String.init)
    }

    // MARK: Processes

    public struct RunResult: Sendable { public let status: Int32; public let output: String }
    public struct SetupError: LocalizedError, Sendable {
        public let message: String
        public init(_ m: String) { message = m }
        public var errorDescription: String? { message }
    }

    /// Runs a program with a minimal environment (no shell secrets), collecting output and passing each line to `onLine`.
    public static func run(_ exe: String, _ args: [String], env extra: [String: String] = [:], timeout: TimeInterval,
                           onLine: (@Sendable (String) -> Void)? = nil) async -> RunResult {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = args
        p.environment = ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin", "HOME": NSHomeDirectory(),
                         "PYTHONUNBUFFERED": "1", "PIP_NO_INPUT": "1"].merging(extra) { $1 }
        p.standardInput = FileHandle.nullDevice
        let pipe = Pipe(); p.standardOutput = pipe; p.standardError = pipe
        let buffer = OutputBuffer(onLine: onLine)
        pipe.fileHandleForReading.readabilityHandler = { h in buffer.append(h.availableData) }
        return await withCheckedContinuation { (c: CheckedContinuation<RunResult, Never>) in
            p.terminationHandler = { proc in
                pipe.fileHandleForReading.readabilityHandler = nil
                buffer.append(pipe.fileHandleForReading.readDataToEndOfFile())
                c.resume(returning: RunResult(status: proc.terminationStatus, output: buffer.text))
            }
            do { try p.run() } catch {
                p.terminationHandler = nil
                c.resume(returning: RunResult(status: -1, output: error.localizedDescription)); return
            }
            DispatchQueue.global().asyncAfter(deadline: .now() + timeout) { if p.isRunning { p.terminate() } }
        }
    }

    private final class OutputBuffer: @unchecked Sendable {
        private let lock = NSLock()
        private var data = Data(), pending = ""
        private let onLine: (@Sendable (String) -> Void)?
        init(onLine: (@Sendable (String) -> Void)?) { self.onLine = onLine }
        func append(_ d: Data) {
            guard !d.isEmpty else { return }
            lock.lock(); data.append(d); pending += String(decoding: d, as: UTF8.self)
            var lines: [String] = []
            while let nl = pending.firstIndex(of: "\n") { lines.append(String(pending[..<nl])); pending = String(pending[pending.index(after: nl)...]) }
            lock.unlock()
            for l in lines where !l.trimmingCharacters(in: .whitespaces).isEmpty { onLine?(l) }
        }
        var text: String { lock.lock(); defer { lock.unlock() }; return String(decoding: data.suffix(64_000), as: UTF8.self) }
    }
}
#endif
