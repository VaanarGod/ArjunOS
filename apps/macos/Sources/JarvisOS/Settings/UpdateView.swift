import SwiftUI
import AppKit
import UserNotifications
import JarvisCore

/// The update check's state (one per app). See `UpdateCheck` for what it contacts and when.
@MainActor @Observable
final class UpdateModel {
    static let shared = UpdateModel()
    enum Phase: Equatable { case idle, checking, upToDate(String), available(UpdateCheck.Release), downloading, downloaded(URL), failed(String) }
    var phase: Phase = .idle
    var progress: ResumableDownload.Progress?
    var autoCheck: Bool = UserDefaults.standard.bool(forKey: UpdateCheck.autoKey) {
        didSet { UserDefaults.standard.set(autoCheck, forKey: UpdateCheck.autoKey) }
    }
    @ObservationIgnored private var task: Task<Void, Never>?

    var busy: Bool { phase == .checking || phase == .downloading }

    func check(quietly: Bool = false) {
        guard !busy else { return }
        phase = .checking
        task = Task {
            do {
                let r = try await UpdateCheck.check(current: AppVersion.running)
                UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: UpdateCheck.lastKey)
                switch r {
                case .upToDate(let latest): phase = .upToDate(latest)
                case .available(let rel): phase = .available(rel); if quietly { notify(rel) }
                }
            } catch { phase = quietly ? .idle : .failed(SetupSupport.describe(error)) }
        }
    }

    /// On launch: only when the person switched the automatic check on, and at most once a day.
    func checkOnLaunchIfDue() { if UpdateCheck.autoCheckDue() { check(quietly: true) } }

    func download(_ r: UpdateCheck.Release) {
        guard !busy else { return }
        phase = .downloading; progress = nil
        let folder = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
        task = Task {
            do {
                let file = try await UpdateCheck.download(r, to: folder) { p in Task { @MainActor in UpdateModel.shared.progress = p } }
                phase = .downloaded(file)
                NSWorkspace.shared.open(file)                         // mounts the disk image; drag the app onto Applications
            } catch {
                phase = (error as? URLError)?.code == .cancelled ? .available(r) : .failed(SetupSupport.describe(error))
            }
        }
    }

    func cancel() { task?.cancel() }

    private func notify(_ r: UpdateCheck.Release) {
        let c = UNMutableNotificationContent()
        c.title = "\(AppName.current) \(r.version) is available"
        c.body = "Open Settings → About to download it."
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "update-\(r.version)", content: c, trigger: nil))
    }
}

/// Settings → About → Updates.
struct UpdateGroup: View {
    @Bindable private var u = UpdateModel.shared

    var body: some View {
        SettingsGroup("Updates", footer: "Checks the ArjunOS releases page on GitHub. Nothing about you or this Mac is sent. Downloads are checked against GitHub's published SHA-256, then the disk image opens: drag the app onto Applications to replace this one. Your chats, settings and models are kept.") {
            SettingRow("This version", subtitle: status) {
                Button(u.phase == .checking ? "Checking…" : "Check now") { u.check() }.buttonStyle(GlassButtonStyle()).disabled(u.busy)
            }
            SettingToggleRow(title: "Check automatically", subtitle: "Once a day when the app opens. Off until you switch it on.", isOn: $u.autoCheck)
            switch u.phase {
            case .available(let r):
                SettingBlock {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("\(r.name) is available").font(.headline)
                        if !r.notes.isEmpty { RichText(key: "release-\(r.version)", markdown: String(r.notes.prefix(4000))) }
                        HStack {
                            if r.dmgURL != nil {
                                Button("Download\(r.dmgBytes.map { " (\(SetupSupport.gb($0)))" } ?? "")") { u.download(r) }.buttonStyle(GlassButtonStyle(prominent: true))
                            }
                            if let page = r.pageURL { Button("Release page") { NSWorkspace.shared.open(page) }.buttonStyle(GlassButtonStyle()) }
                        }
                    }
                }
            case .downloading:
                SettingBlock {
                    VStack(alignment: .leading, spacing: 6) {
                        ProgressView(value: u.progress.map { $0.total > 0 ? Double($0.received) / Double($0.total) : 0 } ?? 0)
                        HStack {
                            Text(u.progress.map { "\(SetupSupport.gb($0.received)) of \(SetupSupport.gb($0.total))" } ?? "Starting…").font(.caption).foregroundStyle(.secondary)
                            Spacer()
                            Button("Cancel") { u.cancel() }.buttonStyle(GlassButtonStyle())
                        }
                    }
                }
            case .downloaded(let f):
                SettingBlock {
                    HStack {
                        SettingStatus(text: "Downloaded and verified. In the window that opened, drag the app onto Applications, then reopen it.", kind: .good)
                        Button("Show") { NSWorkspace.shared.activateFileViewerSelecting([f]) }.buttonStyle(GlassButtonStyle())
                    }
                }
            case .failed(let m): SettingBlock { SettingStatus(text: m, kind: .bad) }
            default: EmptyView()
            }
        }
    }

    private var status: String {
        switch u.phase {
        case .upToDate(let latest): "\(AppVersion.running) · up to date (latest release: \(latest))"
        case .available(let r): "\(AppVersion.running) · \(r.version) is available"
        default: AppVersion.running
        }
    }
}
