import SwiftUI
import JarvisCore

/// Setup page: what the assistant is called. The name replaces "ArjunOS" in the interface and in the model's system prompt
/// (`AppModel.renameAssistant`); the app in Applications and its icon keep their name.
struct SetupNamePage: View {
    @Bindable var wizard: SetupWizardModel
    @Environment(AppModel.self) private var model
    @FocusState private var focused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Name your assistant").font(.title2.bold())
            Text("Pick what you want to call it. The app uses this name everywhere you see it, and the assistant introduces itself by it in chat.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            TextField(AppName.fallback, text: $wizard.nameDraft)
                .textFieldStyle(.plain).font(.title2).padding(12)
                .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 12))
                .focused($focused)
                .onSubmit { model.renameAssistant(wizard.nameDraft); wizard.page = .permissions }
            let preview = AppName.clean(wizard.nameDraft)
            VStack(alignment: .leading, spacing: 6) {
                Label("“Hi, I'm \(preview). How can I help?”", systemImage: "bubble.left.fill")
                Label("Menu bar: “\(preview) is ready”", systemImage: "menubar.rectangle")
            }.font(.callout).foregroundStyle(.secondary)
            Text("Up to \(AppName.maxLength) characters. Leave it empty to keep ArjunOS. The app in Applications, its icon and the macOS menu keep the name ArjunOS. Change it any time in Settings → General.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Spacer()
        }
        .onAppear { if wizard.nameDraft.isEmpty { wizard.nameDraft = model.assistantName == AppName.fallback ? "" : model.assistantName }; focused = true }
    }
}

/// Setup page: optional voice downloads (speech input, spoken replies), with sizes before anything is fetched.
struct SetupVoicePage: View {
    @Bindable var wizard: SetupWizardModel

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Voice (optional)").font(.title2.bold())
            Text("Talk to \(AppName.current) and hear answers read aloud. These run on this Mac. Without them, push-to-talk and spoken replies use Apple's built-in speech, so you can skip this and add voices later in Settings → Voice.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            choice(on: $wizard.voiceInput, symbol: "mic.fill", title: "Speech input (Whisper base, English)",
                   ids: [SetupWizardModel.voiceInputItem], note: "Accurate push-to-talk and the wake phrase.")
            choice(on: $wizard.voiceOutput, symbol: "speaker.wave.2.fill", title: "Natural spoken replies (Kokoro, 54 voices)",
                   ids: [SetupWizardModel.voiceOutputItem], note: "Pick your favourite voice later in Settings → Voice.")
            if wizard.voiceInput || wizard.voiceOutput, let rt = wizard.item(SetupWizardModel.voiceRuntime) {
                Text("Both use the sherpa-onnx speech runtime (\(rt.installed ? "already installed" : SetupSupport.gb(Int64(rt.size)))).")
                    .font(.caption).foregroundStyle(.secondary)
            }
            phaseView
            SetupLogView(lines: wizard.log)
        }
        .onAppear { if wizard.voicePhase == .idle || wizard.voiceItems.isEmpty { wizard.loadVoiceItems() } }
        .onChange(of: wizard.voiceInput) { _, _ in wizard.voiceChoiceChanged() }
        .onChange(of: wizard.voiceOutput) { _, _ in wizard.voiceChoiceChanged() }
    }

    private func choice(on: Binding<Bool>, symbol: String, title: String, ids: [String], note: String) -> some View {
        let items = ids.compactMap(wizard.item)
        let installed = !items.isEmpty && items.allSatisfy(\.installed)
        let size = items.reduce(Int64(0)) { $0 + Int64($1.size) }
        return HStack(spacing: 12) {
            Toggle("", isOn: on).labelsHidden().toggleStyle(.checkbox).disabled(wizard.voiceBusy)
            Image(systemName: symbol).foregroundStyle(Theme.accent).frame(width: 20)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.body.weight(.medium))
                Text(note).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Text(installed ? "Installed" : (size > 0 ? SetupSupport.gb(size) : "…")).font(.callout).foregroundStyle(installed ? .green : .secondary)
        }
        .padding(10).background(Color.white.opacity(0.04), in: RoundedRectangle(cornerRadius: 12))
    }

    @ViewBuilder private var phaseView: some View {
        switch wizard.voicePhase {
        case .loading: HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Checking what's installed…") }
        case .idle, .skipped:
            HStack {
                if wizard.voiceNeeded.isEmpty {
                    Text("Nothing selected.").foregroundStyle(.secondary)
                } else if wizard.voiceBytesToGet == 0 {
                    Button("Use these") { wizard.downloadVoice() }.buttonStyle(GlassButtonStyle(prominent: true))
                } else {
                    Button("Download \(SetupSupport.gb(wizard.voiceBytesToGet))") { wizard.downloadVoice() }.buttonStyle(GlassButtonStyle(prominent: true))
                }
                Button(wizard.voicePhase == .skipped ? "Skipped" : "Skip voice") { wizard.skipVoice() }
                    .buttonStyle(GlassButtonStyle()).disabled(wizard.voicePhase == .skipped)
            }
        case .downloading:
            let p = wizard.voiceProgress
            VStack(alignment: .leading, spacing: 6) {
                ProgressView(value: p.total > 0 ? min(1, Double(p.done) / Double(p.total)) : 0)
                HStack {
                    Text("Downloading voice…"); Spacer()
                    Text("\(SetupSupport.gb(p.done)) of \(SetupSupport.gb(p.total))").monospacedDigit()
                }.font(.caption).foregroundStyle(.secondary)
                Button("Pause") { wizard.pauseVoice() }.buttonStyle(GlassButtonStyle())
            }
        case .paused:
            HStack {
                SettingStatus(text: "Paused. What was downloaded is kept.", kind: .warning)
                Button("Resume") { wizard.downloadVoice() }.buttonStyle(GlassButtonStyle(prominent: true))
                Button("Skip voice") { wizard.skipVoice() }.buttonStyle(GlassButtonStyle())
            }
        case .ready: SettingStatus(text: "Voice is ready.", kind: .good)
        case .failed(let m):
            VStack(alignment: .leading, spacing: 8) {
                SettingStatus(text: m, kind: .bad)
                HStack {
                    Button("Retry") { wizard.voiceItems.isEmpty ? wizard.loadVoiceItems() : wizard.downloadVoice() }.buttonStyle(GlassButtonStyle(prominent: true))
                    Button("Skip voice") { wizard.skipVoice() }.buttonStyle(GlassButtonStyle())
                }
            }
        }
    }
}
