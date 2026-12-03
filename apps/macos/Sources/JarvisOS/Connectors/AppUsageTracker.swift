import Foundation
import AppKit
import SQLite3

/// Learns which apps are used most each day, so Connectors can suggest MCP servers for them. Stays on this Mac.
///
/// Two local sources, no network:
/// 1. Its own tally: front-app switches from `NSWorkspace` (event-driven, no timer). Seconds per app per day,
///    kept 14 days in `~/Library/Application Support/JarvisOS/app-usage.json`.
/// 2. Screen Time history in `knowledgeC.db` (`/app/usage`), read once when the page opens, only if macOS already
///    lets the app read it (Full Disk Access); otherwise silently skipped.
@MainActor
final class AppUsageTracker {
    static let shared = AppUsageTracker()
    static let enabledKey = "connectorsUsageTracking"           // on unless switched off on the Connectors page
    static var isEnabled: Bool { UserDefaults.standard.object(forKey: enabledKey) as? Bool ?? true }

    /// day ("2026-12-02") → bundle id → seconds
    private(set) var days: [String: [String: Double]] = [:]
    private var front: (id: String, since: Date)?
    private var observers: [NSObjectProtocol] = []
    private var lastSave = Date.distantPast
    private var loaded = false

    private static let file: URL = {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("JarvisOS", isDirectory: true)
        return dir.appendingPathComponent("app-usage.json")
    }()
    /// System helpers that are never "apps you use".
    private static let ignored: Set<String> = ["com.apple.loginwindow", "com.apple.dock", "com.apple.systemuiserver", "com.apple.controlcenter",
                                               "com.apple.notificationcenterui", "com.apple.Spotlight", "com.apple.ScreenSaver.Engine"]

    func startIfEnabled() { if Self.isEnabled { start() } }

    func start() {
        guard observers.isEmpty else { return }
        load()
        let nc = NSWorkspace.shared.notificationCenter
        observers.append(nc.addObserver(forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main) { n in
            let id = (n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication)?.bundleIdentifier
            MainActor.assumeIsolated { AppUsageTracker.shared.switchTo(id) }
        })
        for name in [NSWorkspace.willSleepNotification, NSWorkspace.screensDidSleepNotification, NSWorkspace.sessionDidResignActiveNotification] {
            observers.append(nc.addObserver(forName: name, object: nil, queue: .main) { _ in
                MainActor.assumeIsolated { AppUsageTracker.shared.switchTo(nil, save: true) }
            })
        }
        for name in [NSWorkspace.didWakeNotification, NSWorkspace.screensDidWakeNotification, NSWorkspace.sessionDidBecomeActiveNotification] {
            observers.append(nc.addObserver(forName: name, object: nil, queue: .main) { _ in
                MainActor.assumeIsolated { AppUsageTracker.shared.switchTo(NSWorkspace.shared.frontmostApplication?.bundleIdentifier) }
            })
        }
        observers.append(NotificationCenter.default.addObserver(forName: NSApplication.willTerminateNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated { AppUsageTracker.shared.switchTo(nil, save: true) }
        })
        switchTo(NSWorkspace.shared.frontmostApplication?.bundleIdentifier)
    }

    func stop() {
        switchTo(nil, save: true)
        observers.forEach { NSWorkspace.shared.notificationCenter.removeObserver($0); NotificationCenter.default.removeObserver($0) }
        observers.removeAll()
    }

    /// Forget everything this tracker recorded.
    func clear() {
        days = [:]; front = front.map { ($0.id, Date()) }
        try? FileManager.default.removeItem(at: Self.file)
    }

    private func switchTo(_ id: String?, save: Bool = false) {
        let now = Date()
        if let f = front {
            let secs = min(now.timeIntervalSince(f.since), 4 * 3600)       // a forgotten-open app overnight doesn't count as hours of use
            if secs >= 2 { days[Self.dayKey(f.since), default: [:]][f.id, default: 0] += secs }
        }
        let own = Bundle.main.bundleIdentifier
        if let id, !Self.ignored.contains(id), id != own { front = (id, now) } else { front = nil }
        if save || now.timeIntervalSince(lastSave) > 120 { persist() }
    }

    // MARK: Reading

    struct Usage: Identifiable { let id: String; let minutesPerDay: Double }

    /// Average minutes per day over the last `window` days, most used first. Merges Screen Time history when readable.
    func ranking(window: Int = 7) async -> [Usage] {
        load()
        if observers.isEmpty == false { switchTo(front?.id) }               // count the app in front right now
        let cutoff = Calendar.current.date(byAdding: .day, value: -window, to: Date())!
        var total: [String: Double] = [:]
        var dayCount = Set<String>()
        for (day, apps) in days where (Self.dayFormatter.date(from: day) ?? .distantPast) >= cutoff {
            dayCount.insert(day)
            for (id, s) in apps { total[id, default: 0] += s }
        }
        let screenTime = await Task.detached(priority: .utility) { Self.readScreenTime(since: cutoff) }.value
        var screenDays = 0
        if let st = screenTime {
            screenDays = st.days
            for (id, s) in st.seconds { total[id] = max(total[id] ?? 0, s) }   // the same use may be in both: keep the larger
        }
        let n = Double(max(1, max(dayCount.count, screenDays)))
        return total.filter { !Self.ignored.contains($0.key) && $0.key != Bundle.main.bundleIdentifier }
            .map { Usage(id: $0.key, minutesPerDay: $0.value / 60 / n) }
            .sorted { $0.minutesPerDay > $1.minutesPerDay }
    }

    var hasOwnData: Bool { load(); return !days.isEmpty }

    // MARK: Storage

    private static let dayFormatter: DateFormatter = {
        let f = DateFormatter(); f.calendar = Calendar(identifier: .gregorian); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy-MM-dd"; return f
    }()
    private static func dayKey(_ d: Date) -> String { dayFormatter.string(from: d) }

    private func load() {
        guard !loaded else { return }
        loaded = true
        if let data = try? Data(contentsOf: Self.file), let d = try? JSONDecoder().decode([String: [String: Double]].self, from: data) { days = d }
    }

    private func persist() {
        lastSave = Date()
        if let cutoff = Calendar.current.date(byAdding: .day, value: -14, to: Date()) {
            days = days.filter { (Self.dayFormatter.date(from: $0.key) ?? .distantPast) >= cutoff }
        }
        guard let data = try? JSONEncoder().encode(days) else { return }
        try? FileManager.default.createDirectory(at: Self.file.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: Self.file, options: .atomic)
    }

    /// Screen Time's `/app/usage` stream. Nil when macOS doesn't allow reading it or it has nothing recent.
    nonisolated static func readScreenTime(since: Date) -> (seconds: [String: Double], days: Int)? {
        let path = NSHomeDirectory() + "/Library/Application Support/Knowledge/knowledgeC.db"
        var db: OpaquePointer?
        guard sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY, nil) == SQLITE_OK else { sqlite3_close(db); return nil }
        defer { sqlite3_close(db) }
        let sql = """
        SELECT ZVALUESTRING, SUM(ZENDDATE - ZSTARTDATE), COUNT(DISTINCT CAST(ZSTARTDATE / 86400 AS INT))
        FROM ZOBJECT WHERE ZSTREAMNAME = '/app/usage' AND ZSTARTDATE > ? AND ZVALUESTRING IS NOT NULL GROUP BY ZVALUESTRING
        """
        var st: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &st, nil) == SQLITE_OK else { return nil }
        defer { sqlite3_finalize(st) }
        sqlite3_bind_double(st, 1, since.timeIntervalSinceReferenceDate)      // Core Data dates count from 2001
        var out: [String: Double] = [:]; var days = 0
        while sqlite3_step(st) == SQLITE_ROW {
            guard let c = sqlite3_column_text(st, 0) else { continue }
            out[String(cString: c)] = sqlite3_column_double(st, 1)
            days = max(days, Int(sqlite3_column_int(st, 2)))
        }
        return out.isEmpty ? nil : (out, days)
    }
}
