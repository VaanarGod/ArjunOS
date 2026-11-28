import SwiftUI
import JarvisCore

/// The composer's mic. Hold to talk (release to transcribe); a click starts, a second click stops.
struct PushToTalkButton: View {
    @Environment(AppModel.self) private var model
    @Binding var draft: String
    @State private var pressing = false
    @State private var startedAt = Date.distantPast

    var body: some View {
        let v = model.voice
        ZStack {
            if v.phase == .recording {
                Circle().fill(Color.red.opacity(0.25)).frame(width: 28 + CGFloat(v.level) * 14, height: 28 + CGFloat(v.level) * 14)
                    .animation(.easeOut(duration: 0.08), value: v.level)
            }
            Image(systemName: v.phase == .recording ? "mic.fill" : (v.phase == .transcribing ? "waveform" : "mic"))
                .foregroundStyle(v.phase == .recording ? Color.red : (v.phase == .transcribing ? Theme.accent : Color.secondary))
                .symbolEffect(.pulse, isActive: v.phase == .transcribing)
                .frame(width: 28, height: 28).contentShape(Circle())
        }
        .frame(width: 32, height: 32)
        .gesture(DragGesture(minimumDistance: 0)
            .onChanged { _ in
                guard !pressing else { return }
                pressing = true
                if v.phase == .recording { return }                      // second click of click-to-toggle: handled on release
                startedAt = Date()
                Task { await v.begin() }
            }
            .onEnded { _ in
                pressing = false
                let held = Date().timeIntervalSince(startedAt)
                if v.phase == .recording && (held > 0.35 || startedAt == .distantPast) { finish() }           // held: release sends; a quick click keeps recording
                else if v.phase == .recording && held <= 0.35 { startedAt = .distantPast }                     // next click stops
            })
        .help(help)
        .accessibilityLabel("Push to talk")
        .accessibilityAddTraits(.isButton)
        .disabled(model.isStreaming)
        .task { v.attach(model) }
    }

    private var help: String {
        switch model.voice.phase {
        case .recording: return "Listening… release (or click) to stop"
        case .transcribing: return "Turning speech into text on this Mac…"
        case .failed(let m): return m
        case .idle: return "Hold to talk (or click to start and stop). Speech is turned into text on this Mac."
        }
    }
    private func finish() {
        Task {
            if let text = await model.voice.end() {
                draft = draft.isEmpty ? text : draft + (draft.hasSuffix(" ") ? "" : " ") + text
            }
        }
    }
}

/// The Voice screen: which engines are installed, which one is used, downloads, a quick test, and spoken replies.
struct VoiceView: View {
    @Environment(AppModel.self) private var model
    @State private var testText = ""
    var body: some View {
        let v = model.voice, s = v.status
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Voice").font(.largeTitle.bold())
                    Text("Hold the mic in the composer to talk. Speech becomes text on this Mac, with Whisper, NVIDIA Parakeet or Apple's on-device recogniser. Answers can be read aloud with a Piper voice or an Apple voice. Nothing is recorded unless you hold the mic, and recordings are deleted right after.")
                        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                if case .failed(let m) = v.phase { SettingStatus(text: m, kind: .warning) }
                if !VoiceModel.canUseMic { SettingStatus(text: "This development build has no microphone permission text, so macOS won't let it record. The packaged app can.", kind: .info) }
                if let s {
                    SettingsGroup("Speech to text", footer: "In use now: \(title(s.stt.active, s.stt)). If the chosen engine isn't installed, the next installed one is used; Apple's recogniser is only used when nothing else is installed and you chose not to download, or when you pick it.") {
                        SettingRow("Engine") {
                            DropdownPicker(options: [SettingOption(value: "auto", title: "Automatic", subtitle: "Whisper, then Parakeet, then Apple")]
                                           + s.stt.engines.map { SettingOption(value: $0.id, title: $0.title, subtitle: $0.ready ? "Installed\($0.via.map { " · \($0)" } ?? "")" : "Not installed") },
                                           selection: Binding(get: { s.stt.setting }, set: { x in Task { await v.setEngines(stt: x) } }), minWidth: 200)
                        }
                        ForEach(s.stt.engines.filter { $0.id != "apple" }) { e in engineRow(e) }
                    }
                    SettingsGroup("Spoken replies") {
                        SettingToggleRow(title: "Read answers aloud", subtitle: "Every finished answer is spoken. Code is skipped.",
                                         isOn: Binding(get: { s.tts.speakReplies ?? false }, set: { x in Task { await v.setEngines(speakReplies: x) } }))
                        SettingRow("Voice") {
                            DropdownPicker(options: [SettingOption(value: "auto", title: "Automatic", subtitle: "Piper when installed, else an Apple voice")]
                                           + s.tts.engines.map { SettingOption(value: $0.id, title: $0.title, subtitle: $0.ready ? "Installed" : "Not installed") },
                                           selection: Binding(get: { s.tts.setting }, set: { x in Task { await v.setEngines(tts: x) } }), minWidth: 200)
                        }
                        ForEach(s.tts.engines.filter { $0.id != "apple" }) { e in engineRow(e) }
                        SettingRow("Try it") {
                            HStack {
                                TextField("Say something…", text: $testText).textFieldStyle(.roundedBorder).frame(width: 220)
                                Button(v.speaking ? "Stop" : "Speak") { Task { if v.speaking { v.stopSpeaking() } else { await v.speak(testText.isEmpty ? "Hello, I'm \(model.assistantName)." : testText) } } }
                                    .buttonStyle(GlassButtonStyle())
                            }
                        }
                    }
                    SettingsGroup("Try speech to text") {
                        SettingRow("Hold the mic and speak", subtitle: v.lastTranscript.map { "“\($0.text)” (\($0.engine), \(String(format: "%.1f", $0.seconds)) s)" }) {
                            PushToTalkButton(draft: $testText)
                        }
                    }
                } else { ProgressView().controlSize(.small) }
            }
            .padding(24).frame(maxWidth: 760, alignment: .leading).frame(maxWidth: .infinity)
        }
        .task { v.attach(model); model.downloads.attach(model); await model.downloads.refresh(); await v.refresh() }
    }

    private func title(_ id: String, _ side: VoiceSide) -> String { side.engine(id)?.title ?? id }

    @ViewBuilder private func engineRow(_ e: VoiceEngineInfo) -> some View {
        let items = e.offer.compactMap { model.downloads.item($0) }
        SettingRow(e.title, subtitle: e.ready ? "Installed (runs with \(e.via ?? "a local program"))" :
                    "Needs " + items.map { "\($0.title) (\(ByteText.of($0.size)), \($0.license))" }.joined(separator: " and ")) {
            if e.ready { Label("Ready", systemImage: "checkmark.circle.fill").foregroundStyle(.green).font(.callout) }
            else { Button("Download…") { model.voice.offerDownloads(e.offer) }.buttonStyle(GlassButtonStyle()).disabled(model.downloads.overview?.offline == true) }
        }
        ForEach(items.filter { $0.job != nil && !$0.installed }) { it in SettingBlock { DownloadProgressRow(item: it) } }
    }
}
