import SwiftUI
import Observation

/// Developer-only: rebuild, re-sign and reinstall the iPhone app from a local ArjunOS checkout
/// (runs `scripts/install-iphone.sh --launch`). Free Apple ID signing lasts 7 days, so this saves a trip to Xcode.
/// Shown only on a Mac that has the source checkout with that script (default ~/Downloads/jarvis-os,
/// or the folder in the `devRepoPath` user default), so everyone else never sees it.
@MainActor @Observable
final class IPhoneRedeployModel {
    enum State: Equatable { case idle, running, done, failed(String) }

    private(set) var state: State = .idle
    private(set) var lines: [String] = []
    private var process: Process?

    static var repoURL: URL? {
        let custom = UserDefaults.standard.string(forKey: "devRepoPath").map { URL(fileURLWithPath: ($0 as NSString).expandingTildeInPath) }
        let candidates = [custom, FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Downloads/jarvis-os")].compactMap { $0 }
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0.appendingPathComponent("scripts/install-iphone.sh").path) }
    }

    func run() {
        guard state != .running, let repo = Self.repoURL else { return }
        lines = []; state = .running
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/bash")
        p.arguments = [repo.appendingPathComponent("scripts/install-iphone.sh").path, "--launch"]
        p.currentDirectoryURL = repo
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
        let tmp = repo.appendingPathComponent(".borrowed-src/scratch/tmp")
        if FileManager.default.fileExists(atPath: tmp.path) { env["TMPDIR"] = tmp.path }
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe; p.standardError = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            let new = text.split(whereSeparator: \.isNewline).map(String.init).filter { !$0.contains("IDERunDestination") }
            Task { @MainActor in self?.append(new) }
        }
        p.terminationHandler = { [weak self] proc in
            pipe.fileHandleForReading.readabilityHandler = nil
            let ok = proc.terminationStatus == 0
            Task { @MainActor in
                guard let self else { return }
                self.process = nil
                self.state = ok ? .done : .failed(self.lines.last(where: { $0.hasPrefix("error:") }) ?? "The script stopped with code \(proc.terminationStatus).")
            }
        }
        do { try p.run(); process = p } catch { state = .failed(error.localizedDescription) }
    }

    func cancel() { process?.terminate() }

    private func append(_ new: [String]) {
        lines.append(contentsOf: new)
        if lines.count > 40 { lines.removeFirst(lines.count - 40) }
    }
}

/// The "Developer: iPhone app" group on Settings → Remote access. Renders nothing without the source checkout.
struct IPhoneRedeployGroup: View {
    @State private var m = IPhoneRedeployModel()

    var body: some View {
        if let repo = IPhoneRedeployModel.repoURL {
            SettingsGroup("Developer: iPhone app", footer: "Builds the iPhone app from \(repo.path), signs it with your Apple ID and installs and opens it on your connected iPhone. With a free Apple ID the signing lasts 7 days, so run this again each week. Keep the phone unlocked. Shown only because this Mac has the source checkout.") {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Redeploy to iPhone").font(.body)
                        Text("Runs scripts/install-iphone.sh --launch (takes about a minute).").font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if m.state == .running {
                        ProgressView().controlSize(.small)
                        Button("Stop") { m.cancel() }.buttonStyle(GlassButtonStyle())
                    } else {
                        Button("Redeploy") { m.run() }.buttonStyle(GlassButtonStyle(prominent: true))
                    }
                }
                switch m.state {
                case .done: SettingStatus(text: "Installed and opened on the iPhone.", kind: .good)
                case .failed(let why): SettingStatus(text: why, kind: .bad)
                default: EmptyView()
                }
                if !m.lines.isEmpty {
                    ScrollView {
                        Text(m.lines.joined(separator: "\n"))
                            .font(.caption.monospaced()).foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                    }
                    .frame(maxHeight: 120)
                }
            }
        }
    }
}
