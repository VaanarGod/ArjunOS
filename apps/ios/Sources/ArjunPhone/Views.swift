// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import VisionKit
import AVFoundation
import Speech
import JarvisCore

@main
struct ArjunPhoneApp: App {
    @State private var model = PhoneModel()
    @State private var voice = VoiceController()
    @Environment(\.scenePhase) private var scenePhase
    var body: some Scene {
        WindowGroup {
            RootView().environment(model).environment(voice).preferredColorScheme(.dark).tint(PhoneTheme.accent)
                .onAppear {
                    voice.model = model
                    model.onReply = { text in voice.replied(text) }
                    model.onDelta = { text in voice.replyGrew(text) }
                }
        }
        .onChange(of: scenePhase) { _, p in
            switch p {
            case .active: Task { await model.connect() }
            case .background: model.pause(); Task { await voice.stopAll() }
            default: break
            }
        }
    }
}

struct RootView: View {
    enum Tab: Hashable { case home, chats, voice, settings }
    @Environment(PhoneModel.self) private var model
    @State private var tab: Tab = .home
    @State private var openChat: UUID?
    var body: some View {
        Group {
            if model.pairing == nil { PairView().transition(.opacity) }
            else {
                TabView(selection: $tab) {
                    DashboardView(tab: $tab, openChat: $openChat).tabItem { Label("Home", systemImage: "house.fill") }.tag(Tab.home)
                    ConversationsView(openChat: $openChat).tabItem { Label("Chats", systemImage: "bubble.left.and.bubble.right.fill") }.tag(Tab.chats)
                    VoiceScreen().tabItem { Label("Voice", systemImage: "waveform") }.tag(Tab.voice)
                    PhoneSettings().tabItem { Label("Settings", systemImage: "gearshape.fill") }.tag(Tab.settings)
                }
                .overlay(alignment: .top) { ConnectionBanner() }
                .transition(.opacity)
            }
        }
        .animation(PhoneTheme.spring, value: model.pairing == nil)
    }
}

/// A slim banner while the Mac can't be reached; it goes away by itself when the connection comes back.
struct ConnectionBanner: View {
    @Environment(PhoneModel.self) private var model
    var body: some View {
        Group {
            if case .offline = model.link {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.mini).tint(.white)
                    Text(model.retryIn.map { "Can't reach your Mac. Retrying in \($0) s" } ?? "Reconnecting to your Mac…").font(.caption.weight(.medium))
                    Spacer()
                    Button("Retry") { Task { await model.connect() } }.font(.caption.bold())
                }
                .foregroundStyle(.white).padding(.horizontal, 14).padding(.vertical, 8)
                .background(PhoneTheme.waiting.opacity(0.92), in: Capsule())
                .padding(.horizontal, 12).padding(.top, 2)
                .transition(.move(edge: .top).combined(with: .opacity))
            }
        }
        .animation(PhoneTheme.spring, value: model.link)
    }
}

// MARK: - Pairing

struct PairView: View {
    @Environment(PhoneModel.self) private var model
    @State private var code = ""
    @State private var scanning = false
    @State private var busy = false
    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text("On your Mac, open ArjunOS → Settings → Remote access, switch it on and click **Show pairing code**. Then scan the code, or paste the link. For use away from home, pick the Tailscale address first.")
                }
                if DataScannerViewController.isSupported {
                    Button { scanning = true } label: { Label("Scan the pairing code", systemImage: "qrcode.viewfinder") }
                }
                Section("Or paste the pairing link") {
                    TextField("http://…/#t=…", text: $code, axis: .vertical).textInputAutocapitalization(.never).autocorrectionDisabled()
                    Button(busy ? "Connecting…" : "Connect") { connect(code) }.disabled(code.isEmpty || busy)
                }
                if let e = model.error { Section { Text(e).foregroundStyle(.red) } }
                Section { Text("Works on the same Wi-Fi as the Mac, or anywhere with Tailscale on both. Nothing goes through the cloud.").font(.footnote).foregroundStyle(.secondary) }
            }
            .scrollContentBackground(.hidden).background(PhoneTheme.window.ignoresSafeArea())
            .navigationTitle("Pair with your Mac")
            .sheet(isPresented: $scanning) {
                QRScanner { found in scanning = false; connect(found) }.ignoresSafeArea()
            }
        }
    }
    private func connect(_ c: String) { busy = true; Task { _ = await model.pair(with: c); busy = false } }
}

struct QRScanner: UIViewControllerRepresentable {
    let onFound: (String) -> Void
    func makeUIViewController(context: Context) -> DataScannerViewController {
        let vc = DataScannerViewController(recognizedDataTypes: [.barcode(symbologies: [.qr])], qualityLevel: .balanced, isHighlightingEnabled: true)
        vc.delegate = context.coordinator
        try? vc.startScanning()
        return vc
    }
    func updateUIViewController(_ vc: DataScannerViewController, context: Context) {}
    func makeCoordinator() -> Coordinator { Coordinator(onFound) }
    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        let onFound: (String) -> Void; var done = false
        init(_ f: @escaping (String) -> Void) { onFound = f }
        func dataScanner(_ s: DataScannerViewController, didAdd items: [RecognizedItem], allItems: [RecognizedItem]) {
            for case .barcode(let b) in items { if let v = b.payloadStringValue, !done { done = true; s.stopScanning(); onFound(v) } }
        }
    }
}

// MARK: - Conversation list

struct ConversationsView: View {
    @Environment(PhoneModel.self) private var model
    @Binding var openChat: UUID?
    @State private var path: [UUID] = []
    @State private var search = ""
    var body: some View {
        NavigationStack(path: $path) {
            List {
                ForEach(filtered) { c in
                    NavigationLink(value: c.id) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(c.title).lineLimit(1).foregroundStyle(PhoneTheme.text)
                            Text(c.updatedAt.formatted(.relative(presentation: .named))).font(.caption).foregroundStyle(PhoneTheme.muted)
                        }
                    }
                    .listRowBackground(PhoneTheme.surface)
                    .swipeActions { Button("Delete", role: .destructive) { model.delete(c) } }
                }
                if model.conversations.isEmpty { Text("No chats yet. Start one with the pencil button.").foregroundStyle(.secondary).listRowBackground(PhoneTheme.surface) }
            }
            .scrollContentBackground(.hidden).background(PhoneTheme.window.ignoresSafeArea())
            .searchable(text: $search, prompt: "Search chats")
            .navigationTitle("Chats")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) { Button { model.newConversation(); path = [model.current.id] } label: { Image(systemName: "square.and.pencil") }.accessibilityLabel("New chat") }
            }
            .navigationDestination(for: UUID.self) { id in
                ChatView().onAppear { if model.current.id != id, let c = model.conversations.first(where: { $0.id == id }) { model.open(c) } }
            }
            .refreshable { await model.connect() }          // reconnects and syncs chats with the Mac
            .onChange(of: openChat, initial: true) { _, id in if let id { path = [id]; openChat = nil } }
        }
    }
    private var filtered: [Conversation] {
        let q = search.trimmingCharacters(in: .whitespaces).lowercased()
        return q.isEmpty ? model.conversations : model.conversations.filter { $0.title.lowercased().contains(q) }
    }
}

struct PhoneSettings: View {
    @Environment(PhoneModel.self) private var model
    @State private var showVoice = false
    @State private var showLook = false
    @State private var showHelp = false
    @State private var confirmUnpair = false
    var body: some View {
        NavigationStack {
            Form {
                Section("Mac") {
                    HStack { StatusDot(kind: model.link.dot); Text(model.link.title) }
                    LabeledContent("Mac", value: model.status?.mac ?? "–")
                    LabeledContent("Address", value: model.pairing.map { "\(model.activeHost ?? $0.host):\($0.port)" } ?? "–")
                    if model.link.isOnline { LabeledContent("Connected over", value: model.pairedOverTailscale ? "Tailscale" : "Home Wi-Fi") }
                    LabeledContent("This iPhone", value: model.macName ?? "not connected")
                    if let v = model.status?.version { LabeledContent("ArjunOS on the Mac", value: v) }
                    Button("Check connection") { Task { await model.connect() } }
                    Button("Connection help and Tailscale") { showHelp = true }
                }
                Section {
                    Button("Voice settings") { showVoice = true }
                } header: { Text("Voice") }
                Section {
                    Button("Appearance") { showLook = true }
                } header: { Text("Look") } footer: { Text("Classic or true black with a tint; follows the Mac unless you turn that off.") }
                Section {
                    LabeledContent("Chats", value: model.lastChatSync.map { "Synced \($0.formatted(.relative(presentation: .named)))" } ?? "Not synced yet")
                    Button("Sync chats now") { Task { await model.syncChats() } }.disabled(!model.link.isOnline)
                } header: { Text("Chat history") } footer: { Text("Chats are shared with the Mac both ways; the newest version of a chat wins. Deleting a chat removes it on both (the Mac keeps a copy in its trash folder).") }
                Section {
                    LabeledContent("Agents and activity", value: model.status?.shareActivity == true ? "Shared" : "Not shared")
                } header: { Text("From the Mac") } footer: {
                    Text("To see your agents, running crews and reminders here, turn on Show my agents and activity on paired phones in the Mac's Settings → Remote access.")
                }
                if let e = model.error { Section { Text(e).foregroundStyle(PhoneTheme.bad) } }
                Section {
                    Button("Unpair this iPhone", role: .destructive) { confirmUnpair = true }
                } footer: { Text("Your chats stay on this iPhone, and those already on the Mac stay there.") }
            }
            .scrollContentBackground(.hidden).background(PhoneTheme.window.ignoresSafeArea())
            .navigationTitle("Settings")
            .sheet(isPresented: $showVoice) { VoiceSettingsView() }
            .sheet(isPresented: $showLook) { AppearanceSettingsView() }
            .sheet(isPresented: $showHelp) { TailscaleHelpView() }
            .confirmationDialog("Unpair this iPhone?", isPresented: $confirmUnpair, titleVisibility: .visible) {
                Button("Unpair", role: .destructive) { model.unpair() }
            } message: { Text("You'll need a new pairing code from the Mac to connect again.") }
        }
    }
}

// MARK: - Chat

struct ChatView: View {
    @Environment(PhoneModel.self) private var model
    @Environment(VoiceController.self) private var speaker
    @State private var draft = ""
    @State private var voice = VoiceNote()
    @State private var showModels = false
    @FocusState private var focused: Bool
    var body: some View {
        VStack(spacing: 0) {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        if model.current.messages.isEmpty { empty }
                        ForEach(model.current.messages) { m in
                            Bubble(message: m, streaming: model.streaming && m.id == model.current.messages.last?.id) { speaker.speak(m.content) }
                                .id(m.id)
                                .transition(.asymmetric(insertion: .move(edge: .bottom).combined(with: .opacity), removal: .opacity))
                        }
                    }
                    .padding()
                    .animation(PhoneTheme.spring, value: model.current.messages.count)
                }
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: model.current.messages.last?.content) { _, _ in if let id = model.current.messages.last?.id { proxy.scrollTo(id, anchor: .bottom) } }
            }
            if let e = model.error { Text(e).font(.footnote).foregroundStyle(PhoneTheme.bad).padding(.horizontal) }
            if !model.pendingPhotos.isEmpty { PendingPhotoStrip().background(PhoneTheme.surface.opacity(0.9)) }
            composer
            if let e = voice.error { Text(e).font(.footnote).foregroundStyle(PhoneTheme.warn).padding(.bottom, 6) }
        }
        .background(PhoneTheme.window.ignoresSafeArea())
        .navigationTitle(model.current.title).navigationBarTitleDisplayMode(.inline)
        .toolbar {
            Button { showModels = true } label: {
                HStack(spacing: 4) {
                    StatusDot(kind: model.link.dot)
                    Text(model.activeAgent?.name ?? model.activeModel?.id ?? "Model").lineLimit(1).font(.subheadline)
                    Image(systemName: "chevron.down").font(.caption2)
                }
            }
        }
        .sheet(isPresented: $showModels) { ModelPicker().presentationDetents([.medium, .large]) }
    }

    private var empty: some View {
        VStack(spacing: 10) {
            VoiceOrb(phase: .idle, level: 0, size: 90)
            Text("Ask ArjunOS anything").font(.headline).foregroundStyle(PhoneTheme.text)
            Text("Answers come from \(model.activeModel?.id ?? "your Mac's models")\(model.activeAgent.map { " as \($0.name)" } ?? "").").font(.footnote).foregroundStyle(PhoneTheme.muted).multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity).padding(.top, 60)
    }

    private var composer: some View {
        HStack(alignment: .bottom, spacing: 8) {
            ChatPhotoButton()
            Button { Task { await voice.toggle { text in draft = draft.isEmpty ? text : draft + " " + text } } } label: {
                Image(systemName: voice.recording ? "stop.circle.fill" : "mic.circle").font(.title2).foregroundStyle(voice.recording ? PhoneTheme.bad : PhoneTheme.muted)
                    .symbolEffect(.pulse, isActive: voice.recording)
            }
            .accessibilityLabel(voice.recording ? "Stop dictation" : "Dictate")
            TextField("Message", text: $draft, axis: .vertical).lineLimit(1...6).padding(.horizontal, 12).padding(.vertical, 9)
                .background(PhoneTheme.raised, in: RoundedRectangle(cornerRadius: 18)).focused($focused)
            if model.streaming {
                Button { model.stop() } label: { Image(systemName: "stop.circle.fill").font(.title).foregroundStyle(PhoneTheme.text) }.accessibilityLabel("Stop answer")
            } else {
                Button { UIImpactFeedbackGenerator(style: .light).impactOccurred(); model.send(draft); draft = "" } label: {
                    Image(systemName: "arrow.up.circle.fill").font(.title).foregroundStyle(canSend ? PhoneTheme.accent : PhoneTheme.muted)
                }
                .disabled(!canSend).accessibilityLabel("Send")
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(PhoneTheme.surface.opacity(0.9))
        .overlay(alignment: .top) { Rectangle().fill(PhoneTheme.hairline).frame(height: 1) }
    }
    private var canSend: Bool { !draft.trimmingCharacters(in: .whitespaces).isEmpty || !model.pendingPhotos.isEmpty }
}

/// One message, styled like the Mac's chat: your words in a tinted bubble on the right, answers full-width on the left.
struct Bubble: View {
    let message: ChatMessage
    var streaming: Bool
    var speak: () -> Void
    var body: some View {
        let mine = message.role == "user"
        VStack(alignment: mine ? .trailing : .leading, spacing: 4) {
            if let photos = message.attachments?.compactMap(\.imageBase64), !photos.isEmpty {
                HStack(spacing: 6) {
                    ForEach(Array(photos.enumerated()), id: \.offset) { _, b in
                        if let d = Data(base64Encoded: b), let img = UIImage(data: d) {
                            Image(uiImage: img).resizable().scaledToFill().frame(width: 96, height: 96).clipShape(RoundedRectangle(cornerRadius: 12))
                        }
                    }
                }
            }
            if message.content.isEmpty && streaming { TypingDots().padding(12).background(PhoneTheme.surface, in: RoundedRectangle(cornerRadius: 16)) }
            else {
                Text(LocalizedStringKey(message.content)).textSelection(.enabled).foregroundStyle(PhoneTheme.text)
                    .padding(.horizontal, mine ? 12 : 2).padding(.vertical, mine ? 9 : 2)
                    .background(mine ? PhoneTheme.user : .clear, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
                    .contextMenu {
                        Button { UIPasteboard.general.string = message.content } label: { Label("Copy", systemImage: "doc.on.doc") }
                        if !mine { Button(action: speak) { Label("Read aloud", systemImage: "speaker.wave.2") } }
                    }
            }
            if !mine, let m = message.model, !streaming {
                Text(m.split(separator: "|").last.map(String.init) ?? m).font(.caption2).foregroundStyle(PhoneTheme.muted)
            }
        }
        .frame(maxWidth: .infinity, alignment: mine ? .trailing : .leading)
        .padding(mine ? .leading : .trailing, mine ? 40 : 0)
    }
}

/// Three dots while the first words of an answer are on their way (animates only while shown).
struct TypingDots: View {
    var body: some View {
        TimelineView(.animation) { tl in
            let t = tl.date.timeIntervalSinceReferenceDate
            HStack(spacing: 5) {
                ForEach(0..<3, id: \.self) { i in
                    Circle().fill(PhoneTheme.muted).frame(width: 7, height: 7)
                        .opacity(0.35 + 0.65 * max(0, sin(t * 5 - Double(i) * 0.7)))
                }
            }
        }
        .accessibilityLabel("Thinking")
    }
}

/// Voice messages: recorded and turned into text ON this iPhone (Apple's on-device speech recognition), then sent as text.
@MainActor @Observable
final class VoiceNote {
    var recording = false
    var error: String?
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var text = ""
    private var onText: ((String) -> Void)?

    func toggle(_ done: @escaping (String) -> Void) async {
        if recording { finish(); return }
        let auth: SFSpeechRecognizerAuthorizationStatus = await withCheckedContinuation { c in SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0) } }
        guard auth == .authorized, await AVAudioApplication.requestRecordPermission() else { error = "Allow microphone and speech recognition in Settings → ArjunOS."; return }
        guard let rec = SFSpeechRecognizer(), rec.supportsOnDeviceRecognition else { error = "This iPhone can't recognise speech on-device for your language."; return }
        do {
            try AVAudioSession.sharedInstance().setCategory(.record, mode: .measurement, options: .duckOthers)
            try AVAudioSession.sharedInstance().setActive(true, options: .notifyOthersOnDeactivation)
        } catch { self.error = error.localizedDescription; return }
        let req = SFSpeechAudioBufferRecognitionRequest(); req.requiresOnDeviceRecognition = true; req.shouldReportPartialResults = true
        request = req; text = ""; onText = done; error = nil
        let input = engine.inputNode
        input.installTap(onBus: 0, bufferSize: 2048, format: input.outputFormat(forBus: 0)) { [weak req] b, _ in req?.append(b) }
        do { engine.prepare(); try engine.start() } catch { self.error = error.localizedDescription; return }
        recording = true
        task = rec.recognitionTask(with: req) { [weak self] r, _ in
            Task { @MainActor in if let r { self?.text = r.bestTranscription.formattedString } }
        }
    }

    private func finish() {
        engine.stop(); engine.inputNode.removeTap(onBus: 0); request?.endAudio(); recording = false
        let t = text, cb = onText
        Task { try? await Task.sleep(for: .milliseconds(400)); self.task?.cancel(); if !t.isEmpty { cb?(t) } }
        try? AVAudioSession.sharedInstance().setActive(false)
    }
}
