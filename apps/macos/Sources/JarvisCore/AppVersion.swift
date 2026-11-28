import Foundation

/// The ArjunOS version, shared by the Mac app, the iPhone app and the bridge.
/// The VERSION file at the repo root is the source of truth; `scripts/version.sh bump` rewrites the two values below.
public enum AppVersion {
    public static let current = "0.1.0"
    /// major*10000 + minor*100 + patch, so it always rises with the version.
    public static let build = 100

    /// The version of the running app bundle, falling back to `current` when run from `swift build` (no Info.plist).
    public static var running: String {
        (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? current
    }
    public static var runningBuild: String {
        (Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String) ?? String(build)
    }

    /// True when the bridge reports a different version than the app, e.g. a stale bridge left from an older install.
    public static func bridgeMismatch(_ bridgeVersion: String?) -> Bool {
        guard let b = bridgeVersion, !b.isEmpty else { return false }
        return b != running
    }
}
