import Foundation
#if os(macOS)

/// Looks for a newer ArjunOS on the project's GitHub Releases page (api.github.com, no account, nothing about this Mac is sent
/// except the request itself). Off until the person presses "Check now" or switches on the automatic check (at most once a day,
/// on launch, no timer). Downloads the release's .dmg only after a click, checks it against the SHA-256 GitHub publishes for it,
/// and opens it in Finder; installing is the usual drag to Applications.
public enum UpdateCheck {
    public static let repo = "VaanarGod/ArjunOS"
    public static let latestURL = URL(string: "https://api.github.com/repos/\(repo)/releases/latest")!

    public struct Release: Sendable, Equatable {
        public var version: String            // "0.3.0"
        public var name: String
        public var notes: String              // Markdown body of the release
        public var pageURL: URL?
        public var dmgURL: URL?
        public var dmgName: String?
        public var dmgBytes: Int64?
        public var dmgSHA256: String?         // from the asset's "digest" ("sha256:…")
    }

    public enum Result: Sendable, Equatable {
        case upToDate(latest: String)
        case available(Release)
    }

    /// "v0.3.0", "ArjunOS 0.3.0", "0.3" → Version
    public static func version(of tag: String) -> BridgeSetup.Version? {
        guard let r = tag.range(of: #"(\d+)\.(\d+)(?:\.(\d+))?"#, options: .regularExpression) else { return nil }
        let n = tag[r].split(separator: ".").compactMap { Int($0) }
        return n.count >= 2 ? .init(n[0], n[1], n.count > 2 ? n[2] : 0) : nil
    }

    public static func parse(_ data: Data) throws -> Release {
        guard let o = try JSONSerialization.jsonObject(with: data) as? [String: Any], let tag = o["tag_name"] as? String,
              let v = version(of: tag) ?? (o["name"] as? String).flatMap(version(of:)) else {
            throw BridgeSetup.SetupError("GitHub's answer had no release version.")
        }
        let assets = o["assets"] as? [[String: Any]] ?? []
        let dmg = assets.first { ($0["name"] as? String)?.lowercased().hasSuffix(".dmg") == true }
        let digest = (dmg?["digest"] as? String).flatMap { $0.hasPrefix("sha256:") ? String($0.dropFirst(7)) : nil }
        return Release(version: v.description, name: (o["name"] as? String) ?? tag, notes: (o["body"] as? String) ?? "",
                       pageURL: (o["html_url"] as? String).flatMap(URL.init(string:)),
                       dmgURL: (dmg?["browser_download_url"] as? String).flatMap(URL.init(string:)),
                       dmgName: dmg?["name"] as? String, dmgBytes: (dmg?["size"] as? NSNumber)?.int64Value, dmgSHA256: digest)
    }

    public static func compare(_ r: Release, current: String) -> Result {
        guard let latest = version(of: r.version), let mine = version(of: current) else { return .upToDate(latest: r.version) }
        return latest > mine ? .available(r) : .upToDate(latest: r.version)
    }

    public static func check(current: String, session: URLSession = .shared) async throws -> Result {
        var req = URLRequest(url: latestURL, timeoutInterval: 20)
        req.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        req.setValue("ArjunOS-update-check", forHTTPHeaderField: "User-Agent")
        let (data, resp) = try await session.data(for: req)
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        if code == 404 { throw BridgeSetup.SetupError("No releases are published yet.") }
        if code == 403 || code == 429 { throw BridgeSetup.SetupError("GitHub asked to wait a little (rate limit). Try again in an hour.") }
        guard code == 200 else { throw BridgeSetup.SetupError("GitHub answered with HTTP \(code).") }
        return compare(try parse(data), current: current)
    }

    /// Downloads the .dmg into ~/Downloads (resumable) and checks its SHA-256. Throws if the release publishes no checksum or it differs.
    public static func download(_ r: Release, to folder: URL, onProgress: @escaping @Sendable (ResumableDownload.Progress) -> Void) async throws -> URL {
        guard let url = r.dmgURL, let name = r.dmgName else { throw BridgeSetup.SetupError("This release has no .dmg to download. Open the release page instead.") }
        guard let sha = r.dmgSHA256, sha.count == 64 else { throw BridgeSetup.SetupError("GitHub lists no checksum for this download, so it can't be verified. Open the release page instead.") }
        if let bytes = r.dmgBytes, let p = SetupSupport.spaceProblem(needed: bytes, free: SetupSupport.freeBytes(at: folder)) { throw BridgeSetup.SetupError(p) }
        let target = folder.appendingPathComponent(name)
        let file = try await ResumableDownload(url: url, target: target, onProgress: onProgress).run()
        guard try BridgeSetup.sha256Hex(of: file) == sha.lowercased() else {
            try? FileManager.default.removeItem(at: file)
            throw BridgeSetup.SetupError("The download did not match GitHub's checksum, so it was deleted. Try again.")
        }
        return file
    }

    // MARK: Automatic check (off by default)
    public static let autoKey = "updateAutoCheck", lastKey = "updateLastCheck"
    /// True when the automatic check is on and the last one was more than a day ago.
    public static func autoCheckDue(defaults: UserDefaults = .standard, now: Date = Date()) -> Bool {
        guard defaults.bool(forKey: autoKey) else { return false }
        let last = defaults.double(forKey: lastKey)
        return last == 0 || now.timeIntervalSince1970 - last > 86_400
    }
}
#endif
