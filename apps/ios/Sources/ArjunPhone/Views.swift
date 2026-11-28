// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import VisionKit
import AVFoundation
import Speech
import JarvisCore

@main
struct ArjunPhoneApp: App {
    @State private var model = PhoneModel()
    var body: some Scene {
        WindowGroup {
            RootView().environment(model).preferredColorScheme(.dark)
        }
    }
}

struct RootView: View {
    @Environment(PhoneModel.self) private var model
    var body: some View {
        if model.pairing == nil { PairView() } else { ConversationsView() }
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
                    Text("On your Mac, open ArjunOS → Settings → Remote access, switch it on and choose **Pair a phone**. Then scan the code, or paste the link.")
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
    @State private var path: [UUID] = []
    @State private var showSettings = false
    var body: some View {
        NavigationStack(path: $path) {
            List {
                ForEach(model.conversations) { c in
                    NavigationLink(value: c.id) {
                        VStack(alignment: .leading) { Text(c.title).lineLimit(1); Text(c.updatedAt.formatted(.relative(presentation: .named))).font(.caption).foregroundStyle(.secondary) }
                    }
                    .swipeActions { Button("Delete", role: .destructive) { model.delete(c) } }
                }
                if model.conversations.isEmpty { Text("No chats yet. Start one with the pencil button.").foregroundStyle(.secondary) }
            }
            .navigationTitle("ArjunOS")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button { showSettings = true } label: { Image(systemName: "gearshape") } }
                ToolbarItem(placement: .topBarTrailing) { Button { model.newConversation(); path = [model.current.id] } label: { Image(systemName: "square.and.pencil") } }
            }
            .navigationDestination(for: UUID.self) { id in
                ChatView().onAppear { if model.current.id != id, let c = model.conversations.first(where: { $0.id == id }) { model.open(c) } }
            }
            .refreshable { await model.connect() }
            .task { await model.connect() }
            .sheet(isPresented: $showSettings) { PhoneSettings() }
        }
    }
}

struct PhoneSettings: View {
    @Environment(PhoneModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            Form {
                Section("Mac") {
                    LabeledContent("Address", value: model.pairing.map { "\($0.host):\($0.port)" } ?? "—")
                    LabeledContent("This phone", value: model.macName ?? "not connected")
                    Button("Check connection") { Task { await model.connect() } }
                }
                if let e = model.error { Section { Text(e).foregroundStyle(.red) } }
                Section { Button("Unpair this iPhone", role: .destructive) { model.unpair(); dismiss() } }
            }
            .navigationTitle("Settings").toolbar { Button("Done") { dismiss() } }
        }
    }
}

// MARK: - Chat

struct ChatView: View {
    @Environment(PhoneModel.self) private var model
    @State private var draft = ""
    @State private var voice = VoiceNote()
    var body: some View {
        VStack(spacing: 0) {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        ForEach(model.current.messages) { m in
                            Text(LocalizedStringKey(m.content.isEmpty ? "…" : m.content)).textSelection(.enabled).padding(10)
                                .background(m.role == "user" ? Color.blue.opacity(0.3) : Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14))
                                .frame(maxWidth: .infinity, alignment: m.role == "user" ? .trailing : .leading).id(m.id)
                        }
                    }.padding()
                }
                .onChange(of: model.current.messages.last?.content) { _, _ in if let id = model.current.messages.last?.id { proxy.scrollTo(id, anchor: .bottom) } }
            }
            if let e = model.error { Text(e).font(.footnote).foregroundStyle(.red).padding(.horizontal) }
            HStack(alignment: .bottom, spacing: 8) {
                Button { Task { await voice.toggle { text in draft = draft.isEmpty ? text : draft + " " + text } } } label: {
                    Image(systemName: voice.recording ? "stop.circle.fill" : "mic.circle").font(.title2).foregroundStyle(voice.recording ? .red : .secondary)
                }
                TextField("Message", text: $draft, axis: .vertical).lineLimit(1...6).padding(8)
                    .background(Color.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
                if model.streaming { Button { model.stop() } label: { Image(systemName: "stop.fill").font(.title2) } }
                else { Button { model.send(draft); draft = "" } label: { Image(systemName: "arrow.up.circle.fill").font(.title2) }.disabled(draft.trimmingCharacters(in: .whitespaces).isEmpty) }
            }
            .padding()
            if let e = voice.error { Text(e).font(.footnote).foregroundStyle(.orange).padding(.bottom, 6) }
        }
        .navigationTitle(model.current.title).navigationBarTitleDisplayMode(.inline)
        .toolbar {
            Menu {
                ForEach(model.models) { m in
                    Button { model.modelRef = m.ref } label: { if model.modelRef == m.ref { Label(m.id, systemImage: "checkmark") } else { Text(m.id + (m.local ? "" : " (cloud)")) } }
                }
                if model.models.isEmpty { Text("No models: is Ollama running on the Mac?") }
            } label: { Label(model.modelRef.map { String($0.split(separator: "|").last ?? "") } ?? "Model", systemImage: "cpu").labelStyle(.titleAndIcon).lineLimit(1) }
        }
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
