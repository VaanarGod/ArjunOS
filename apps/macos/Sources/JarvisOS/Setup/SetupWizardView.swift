import SwiftUI
import AppKit
import JarvisCore

/// The first-run setup popup (both window designs show it over the main window). See `SetupWizardModel`.
struct SetupWizardOverlay: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        ZStack {
            Color.black.opacity(0.55).ignoresSafeArea().contentShape(Rectangle())
            SetupWizardCard(wizard: model.setupWizard)
                .frame(width: 680, height: 620)
                .liquidGlass(in: RoundedRectangle(cornerRadius: 22, style: .continuous))
                .shadow(color: .black.opacity(0.35), radius: 30, y: 12)
        }
    }
}

private struct SetupWizardCard: View {
    @Bindable var wizard: SetupWizardModel
    @Environment(AppModel.self) private var model

    var body: some View {
        VStack(spacing: 0) {
            header.padding(.horizontal, 28).padding(.top, 20)
            Group {
                switch wizard.page {
                case .welcome: welcome
                case .name: SetupNamePage(wizard: wizard)
                case .name:
                Button("Continue") { model.renameAssistant(wizard.nameDraft); wizard.page = .permissions }
                    .buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
            case .permissions: permissions
                case .engine: engine
                case .model: SetupModelPage(wizard: wizard)
                case .voice: SetupVoicePage(wizard: wizard)
                case .verify: SetupVerifyPage(wizard: wizard)
                case .done: done
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top).padding(.horizontal, 28).padding(.top, 16)
            Divider().opacity(0.4)
            footer.padding(.horizontal, 28).padding(.vertical, 14)
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                ForEach(SetupWizardModel.Page.allCases, id: \.self) { p in
                    Capsule().fill(p.rawValue <= wizard.page.rawValue ? Theme.accent : Color.secondary.opacity(0.25)).frame(height: 4)
                }
            }
            HStack {
                Text("Step \(wizard.stepNumber) of \(SetupWizardModel.Page.allCases.count) · \(wizard.page.title)")
                Spacer()
                Text("\(Int(wizard.overallFraction * 100))% set up").monospacedDigit()
            }.font(.caption).foregroundStyle(.secondary)
        }
    }

    // MARK: Pages

    private var welcome: some View {
        VStack(spacing: 16) {
            Spacer(minLength: 6)
            SettingsIconTile(symbol: "sparkles", tint: Theme.accent, size: 64)
            Text("Let's set up \(model.assistantName)").font(.title.bold())
            Text("This happens once and everything stays on this Mac. You can pause, quit and come back: setup picks up where it stopped.")
                .font(.title3).foregroundStyle(.secondary).multilineTextAlignment(.center)
            VStack(alignment: .leading, spacing: 10) {
                step("character.cursor.ibeam", "Give your assistant a name. It is used everywhere in the app.")
                step("hand.raised.fill", "Choose which Mac permissions to allow. All of them are optional.")
                step("shippingbox.fill", "Set up Python and its packages in a private environment (inside the app, no download).")
                step("cpu.fill", "Get the local AI engine (Ollama) and the \(OllamaSetup.defaultModelTitle) model: about \(SetupSupport.gb(OllamaSetup.defaultModelBytes)).")
                step("waveform", "Optionally download voice: speech input and natural spoken replies.")
                step("checkmark.seal.fill", "Check that everything really runs, then open \(model.assistantName).")
            }.padding(.top, 8)
            Spacer()
        }
    }

    private func step(_ symbol: String, _ text: String) -> some View {
        Label { Text(text).fixedSize(horizontal: false, vertical: true) } icon: { Image(systemName: symbol).foregroundStyle(Theme.accent) }
    }

    private var permissions: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Permissions").font(.title2.bold())
            Text("Allow what you want to use. You can skip any of them and change them later in System Settings → Privacy & Security. The status always shows what macOS reports.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(spacing: 8) { ForEach(wizard.permissions) { PermissionRow(item: $0) { wizard.request($0.kind) } } }
            }
        }
        .onAppear { wizard.refreshPermissions() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in wizard.refreshPermissions() }
    }

    private var engine: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Python environment").font(.title2.bold())
            Text("\(model.assistantName) runs a small helper on this Mac for chat, memory and tools. It needs Python and a few packages, kept in Application Support/JarvisOS. Your own Python, if you have one, is not changed.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            SetupStepRow(title: "Python", status: wizard.state.status(.python))
            SetupStepRow(title: "Packages", status: wizard.state.status(.packages))
            status
            SetupLogView(lines: wizard.log)
        }
        .onAppear { if wizard.phase == .idle { wizard.runPythonSetup() } }
    }

    @ViewBuilder private var status: some View {
        switch wizard.phase {
        case .idle: EmptyView()
        case .working(let text): HStack(spacing: 8) { ProgressView().controlSize(.small); Text(text) }
        case .ready: SettingStatus(text: "Python is ready and the bridge is running.", kind: .good)
        case .failed(let m): SettingStatus(text: m, kind: .bad)
        case .askPythonDownload:
            SetupConsent(title: "Download Python?",
                         message: "This Mac has no Python 3.11 or newer. \(model.assistantName) can download a standalone Python \(BridgeSetup.standaloneVersion) (about \(BridgeSetup.standaloneAsset().bytes / 1_000_000) MB) from the python-build-standalone project on GitHub, check its checksum and keep it in Application Support. Or install Python yourself (python.org or Homebrew) and press Check again.",
                         allow: "Download Python", allowAction: wizard.allowPythonDownload, again: wizard.runPythonSetup)
        case .askPackageDownload:
            SetupConsent(title: "Download packages?",
                         message: "The engine needs a few open-source Python packages (\(BridgeSetup.requiredModules.joined(separator: ", "))), about 15 MB, from PyPI (pypi.org).",
                         allow: "Download packages", allowAction: wizard.allowPackageDownload, again: wizard.runPythonSetup)
        }
    }

    private var done: some View {
        VStack(spacing: 16) {
            Spacer(minLength: 10)
            Image(systemName: "checkmark.circle.fill").font(.system(size: 64)).foregroundStyle(.green)
            Text("\(model.assistantName) is ready").font(.title.bold())
            Text(wizard.state.status(.model) == .skipped
                 ? "Everything is set up. Pick or download a chat model from the model menu whenever you like."
                 : "Chat uses \(OllamaSetup.defaultModelTitle) on this Mac. You can switch models any time from the model menu or Settings → Models.")
                .font(.title3).foregroundStyle(.secondary).multilineTextAlignment(.center)
            Text("Run setup again from Settings → Diagnostics. The setup log is kept in Application Support/JarvisOS/logs.")
                .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
            Spacer()
        }
    }

    // MARK: Footer

    private var footer: some View {
        HStack {
            if ![.welcome, .done].contains(wizard.page) {
                Button("Back") { wizard.page = SetupWizardModel.Page(rawValue: wizard.page.rawValue - 1) ?? .welcome }
                    .buttonStyle(GlassButtonStyle()).disabled(wizard.busy)
            }
            if wizard.page != .welcome {
                Button("Show log") { wizard.showLogInFinder() }.buttonStyle(.link).font(.callout)
            }
            Spacer()
            if wizard.page != .done {
                Button("Finish later") { wizard.later() }.buttonStyle(GlassButtonStyle())
                    .help("Your progress is saved. Setup opens on this step next time.")
            }
            switch wizard.page {
            case .welcome:
                Button("Get started") { wizard.nameDraft = model.assistantName; wizard.page = .name }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
            case .name:
                Button("Continue") { model.renameAssistant(wizard.nameDraft); wizard.page = .permissions }
                    .buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
            case .permissions:
                Button("Continue") { wizard.page = .engine }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
            case .engine:
                if case .failed = wizard.phase { Button("Try again") { wizard.runPythonSetup() }.buttonStyle(GlassButtonStyle()) }
                Button("Continue") { wizard.page = .model }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
                    .disabled(wizard.phase != .ready)
            case .model:
                Button("Continue") { wizard.page = .voice }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
                    .disabled(!(wizard.modelPhase == .ready || wizard.modelPhase == .skipped))
            case .voice:
                Button("Continue") { wizard.page = .verify }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
                    .disabled(!(wizard.voicePhase == .ready || wizard.voicePhase == .skipped))
            case .verify:
                Button("Finish") { wizard.complete() }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
                    .disabled(!wizard.verificationPassed)
            case .done:
                Button("Open \(model.assistantName)") { wizard.close() }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
            }
        }
    }
}

// MARK: - Model page

private struct SetupModelPage: View {
    @Bindable var wizard: SetupWizardModel
    @Environment(AppModel.self) private var model

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Local AI model").font(.title2.bold())
            Text("\(model.assistantName) answers with \(OllamaSetup.defaultModelTitle) (`\(wizard.modelName)`, Apache-2.0), run by Ollama on this Mac. Download: about \(SetupSupport.gb(OllamaSetup.defaultModelBytes)). It is stored in Ollama's model folder (~/.ollama/models), so other apps using Ollama share it instead of keeping a second copy.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let free = wizard.freeSpace {
                Label("\(SetupSupport.gb(free)) free on this Mac", systemImage: "internaldrive").font(.caption).foregroundStyle(.secondary)
            }
            SetupStepRow(title: "Inference engine (Ollama)", status: wizard.state.status(.engine),
                         detail: wizard.engineDescription)
            SetupStepRow(title: "\(OllamaSetup.defaultModelTitle) model", status: wizard.state.status(.model))
            phaseView
            SetupLogView(lines: wizard.log)
        }
        .onAppear { if wizard.modelPhase == .idle { wizard.runModelSetup() } }
    }

    @ViewBuilder private var phaseView: some View {
        switch wizard.modelPhase {
        case .idle: EmptyView()
        case .checking(let t): HStack(spacing: 8) { ProgressView().controlSize(.small); Text(t) }
        case .askEngineDownload:
            SetupConsent(title: "Download Ollama?",
                         message: "Ollama runs AI models on this Mac. \(model.assistantName) can download Ollama \(OllamaSetup.asset.version) (\(SetupSupport.gb(OllamaSetup.asset.bytes))) from Ollama's official GitHub releases, check its checksum and Apple signature, and keep it in Application Support (no admin password, nothing in Applications). Or install Ollama yourself from ollama.com and press Check again.",
                         allow: "Download Ollama", allowAction: wizard.allowEngineDownload, again: wizard.runModelSetup)
        case .downloadingEngine:
            progressBlock(title: "Downloading Ollama…", done: wizard.engineDownload?.received ?? 0,
                          total: wizard.engineDownload?.total ?? OllamaSetup.asset.bytes, eta: nil)
        case .pulling:
            progressBlock(title: wizard.pull?.status.capitalizedFirst ?? "Downloading…", done: wizard.pull?.completed ?? 0,
                          total: max(wizard.pull?.total ?? 0, OllamaSetup.defaultModelBytes), eta: wizard.pullETA)
        case .paused(let m):
            VStack(alignment: .leading, spacing: 8) {
                SettingStatus(text: m, kind: .warning)
                HStack {
                    Button("Resume") { wizard.runModelSetup() }.buttonStyle(GlassButtonStyle(prominent: true))
                    Button("Skip for now") { wizard.skipModel() }.buttonStyle(GlassButtonStyle())
                }
            }
        case .ready: SettingStatus(text: "\(wizard.modelName) is downloaded and works with this Ollama.", kind: .good)
        case .skipped:
            VStack(alignment: .leading, spacing: 8) {
                SettingStatus(text: "Skipped. You can download a model later from the model menu.", kind: .warning)
                Button("Download it now") { wizard.runModelSetup() }.buttonStyle(GlassButtonStyle())
            }
        case .failed(let m):
            VStack(alignment: .leading, spacing: 8) {
                SettingStatus(text: m, kind: .bad)
                HStack {
                    Button("Retry") { wizard.runModelSetup() }.buttonStyle(GlassButtonStyle(prominent: true))
                    Button("Skip for now") { wizard.skipModel() }.buttonStyle(GlassButtonStyle())
                }
            }
        }
    }

    private func progressBlock(title: String, done: Int64, total: Int64, eta: String?) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ProgressView(value: total > 0 ? min(1, Double(done) / Double(total)) : 0)
            HStack {
                Text(title).lineLimit(1)
                Spacer()
                Text("\(SetupSupport.gb(done)) of \(SetupSupport.gb(total))\(eta.map { " · \($0)" } ?? "")").monospacedDigit()
            }.font(.caption).foregroundStyle(.secondary)
            HStack {
                Button("Pause") { wizard.pauseModel() }.buttonStyle(GlassButtonStyle())
                Text("Pausing keeps what has been downloaded.").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}

// MARK: - Final check page

private struct SetupVerifyPage: View {
    @Bindable var wizard: SetupWizardModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Final check").font(.title2.bold())
            Text("Setup now starts each part for real and checks the result. Nothing is marked working unless it answered.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            ScrollView {
                VStack(spacing: 6) { ForEach(wizard.checks) { CheckRow(check: $0) } }
            }
            if !wizard.verifying && !wizard.checks.isEmpty {
                if wizard.verificationPassed {
                    SettingStatus(text: "Everything needed works. Items marked in orange are optional.", kind: .good)
                } else {
                    HStack {
                        SettingStatus(text: "Something needs attention. Fix it on its step (Back), then check again.", kind: .bad)
                        Button("Check again") { wizard.runVerification() }.buttonStyle(GlassButtonStyle())
                    }
                }
            }
        }
        .onAppear { if wizard.checks.isEmpty { wizard.runVerification() } }
    }
}

private struct CheckRow: View {
    let check: SetupWizardModel.Check
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Group {
                switch check.state {
                case .waiting: Image(systemName: "circle").foregroundStyle(.secondary)
                case .running: ProgressView().controlSize(.small)
                case .ok: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                case .warn: Image(systemName: "exclamationmark.circle.fill").foregroundStyle(.orange)
                case .fail: Image(systemName: "xmark.circle.fill").foregroundStyle(.red)
                }
            }.frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                Text(check.title).font(.body.weight(.medium))
                if !check.detail.isEmpty { Text(check.detail).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).textSelection(.enabled) }
            }
            Spacer()
        }
        .padding(8).background(Color.white.opacity(0.04), in: RoundedRectangle(cornerRadius: 10))
    }
}

// MARK: - Shared pieces

struct SetupStepRow: View {
    let title: String
    let status: SetupState.Status
    var detail: String? = nil
    var body: some View {
        HStack(spacing: 10) {
            Group {
                switch status {
                case .pending: Image(systemName: "circle").foregroundStyle(.secondary)
                case .running: ProgressView().controlSize(.small)
                case .paused: Image(systemName: "pause.circle.fill").foregroundStyle(.orange)
                case .done: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                case .failed: Image(systemName: "xmark.circle.fill").foregroundStyle(.red)
                case .skipped: Image(systemName: "forward.circle.fill").foregroundStyle(.secondary)
                }
            }.frame(width: 18)
            Text(title).font(.body.weight(.medium))
            if let detail { Text(detail).font(.caption).foregroundStyle(.secondary) }
            Spacer()
            Text(label).font(.caption).foregroundStyle(.secondary)
        }
    }
    private var label: String {
        switch status { case .pending: "Waiting"; case .running: "Working"; case .paused: "Paused"; case .done: "Done"; case .failed: "Failed"; case .skipped: "Skipped" }
    }
}

private struct SetupConsent: View {
    let title: String, message: String, allow: String
    let allowAction: () -> Void, again: () -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(title, systemImage: "arrow.down.circle.fill").font(.headline)
            Text(message).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button(allow, action: allowAction).buttonStyle(GlassButtonStyle(prominent: true))
                Button("Check again", action: again).buttonStyle(GlassButtonStyle())
            }
        }.padding(12).background(Theme.accent.opacity(0.10), in: RoundedRectangle(cornerRadius: 12))
    }
}

struct SetupLogView: View {
    let lines: [String]
    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    ForEach(Array(lines.enumerated()), id: \.offset) { i, line in
                        Text(line).font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled).id(i)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(10)
            }
            .background(Color.black.opacity(0.18), in: RoundedRectangle(cornerRadius: 10))
            .onChange(of: lines.count) { _, n in proxy.scrollTo(n - 1, anchor: .bottom) }
        }
    }
}

private struct PermissionRow: View {
    let item: PermissionItem
    let ask: (PermissionItem) -> Void
    var body: some View {
        HStack(spacing: 12) {
            SettingsIconTile(symbol: item.kind.symbol, tint: item.kind.tint, size: 30)
            VStack(alignment: .leading, spacing: 2) {
                Text(item.kind.title).font(.body.weight(.medium))
                Text(item.kind.why).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer()
            switch item.status {
            case .granted: Label("Allowed", systemImage: "checkmark.circle.fill").font(.callout).foregroundStyle(.green)
            case .denied: Button("Open Settings") { ask(item) }.buttonStyle(GlassButtonStyle())
            case .unknown where item.kind == .fullDisk || item.kind == .localNetwork:
                Button("Open Settings") { if let u = item.kind.settingsURL { NSWorkspace.shared.open(u) } }.buttonStyle(GlassButtonStyle())
                    .help("macOS doesn't let apps check this one. Open Settings to see it.")
            case .notAsked, .unknown: Button(item.kind == .fullDisk ? "Open Settings" : "Allow") { ask(item) }.buttonStyle(GlassButtonStyle())
            }
        }
        .padding(10).background(Color.white.opacity(0.04), in: RoundedRectangle(cornerRadius: 12))
    }
}

private extension String {
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}
