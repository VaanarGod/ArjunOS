// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import PhotosUI
import AVFoundation
import JarvisCore

/// The animated orb. It only animates while the voice is active (listening, thinking or speaking); at rest it's a still image.
struct VoiceOrb: View {
    var phase: VoiceController.Phase
    var level: Double
    var size: CGFloat = 220

    private var tint: [Color] {
        switch phase {
        case .listening: [PhoneTheme.accent, PhoneTheme.hex(0x58e1ff), PhoneTheme.hex(0x7b61ff)]
        case .transcribing, .thinking: [PhoneTheme.hex(0x7b61ff), PhoneTheme.accentSoft, PhoneTheme.hex(0xc56cff)]
        case .speaking: [PhoneTheme.hex(0x3ecf8e), PhoneTheme.accent, PhoneTheme.hex(0x58e1ff)]
        case .idle: [PhoneTheme.accent.opacity(0.8), PhoneTheme.hex(0x4b5bd6), PhoneTheme.hex(0x2a3a55)]
        }
    }

    var body: some View {
        TimelineView(.animation(paused: phase == .idle)) { tl in
            let t = tl.date.timeIntervalSinceReferenceDate
            let lv = phase == .idle ? 0 : level
            let breathe = phase == .thinking || phase == .transcribing ? 0.05 * sin(t * 3) : 0
            ZStack {
                Circle().fill(RadialGradient(colors: [tint[0].opacity(0.35), .clear], center: .center, startRadius: size * 0.2, endRadius: size * 0.75))
                    .scaleEffect(1.05 + lv * 0.35)
                ForEach(0..<3, id: \.self) { i in
                    let a = t * (0.6 + Double(i) * 0.25) + Double(i) * 2.1
                    Ellipse()
                        .fill(LinearGradient(colors: [tint[i], tint[(i + 1) % 3].opacity(0.6)], startPoint: .topLeading, endPoint: .bottomTrailing))
                        .frame(width: size * (0.62 + 0.08 * sin(a)), height: size * (0.56 + 0.08 * cos(a * 1.3)))
                        .offset(x: size * 0.07 * cos(a), y: size * 0.07 * sin(a * 0.9))
                        .rotationEffect(.radians(a * 0.4))
                        .blendMode(.plusLighter)
                        .opacity(0.75)
                }
                Circle().fill(RadialGradient(colors: [.white.opacity(0.55), .clear], center: UnitPoint(x: 0.38, y: 0.32), startRadius: 1, endRadius: size * 0.32))
                    .frame(width: size * 0.62, height: size * 0.62)
                    .blendMode(.plusLighter)
            }
            .frame(width: size, height: size)
            .blur(radius: 6)
            .scaleEffect(1 + lv * 0.18 + breathe)
            .animation(.easeOut(duration: 0.12), value: lv)
        }
        .frame(width: size * 1.3, height: size * 1.3)
        .compositingGroup()
        .accessibilityLabel(Text(label))
    }

    var label: String {
        switch phase { case .idle: "Voice ready"; case .listening: "Listening"; case .transcribing: "Turning speech into text"; case .thinking: "Thinking"; case .speaking: "Speaking" }
    }
}

/// Full-screen voice conversation: hold the button to talk (push-to-talk), or tap the orb for hands-free.
struct VoiceScreen: View {
    @Environment(PhoneModel.self) private var model
    @Environment(VoiceController.self) private var voice
    @State private var holding = false
    @State private var showSettings = false
    @State private var pickedItems: [PhotosPickerItem] = []
    @State private var showLibrary = false
    @State private var showCamera = false

    var body: some View {
        @Bindable var v = voice
        NavigationStack {
            ZStack {
                LinearGradient(colors: [PhoneTheme.window, PhoneTheme.hex(0x101a2e)], startPoint: .top, endPoint: .bottom).ignoresSafeArea()
                VStack(spacing: 18) {
                    header
                    Spacer(minLength: 0)
                    VoiceOrb(phase: voice.phase, level: voice.level)
                        .onTapGesture { tapOrb() }
                        .accessibilityAddTraits(.isButton)
                        .accessibilityHint("Tap to talk hands-free, or to stop.")
                    Text(stateLine).font(.headline).foregroundStyle(PhoneTheme.text).contentTransition(.opacity).animation(.default, value: stateLine)
                    transcript
                    Spacer(minLength: 0)
                    if !model.pendingPhotos.isEmpty { photoStrip }
                    controls
                }
                .padding(.horizontal, 20).padding(.bottom, 14)
            }
            .navigationTitle("Voice").navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) { Button { showSettings = true } label: { Image(systemName: "slider.horizontal.3") }.accessibilityLabel("Voice settings") }
            }
            .sheet(isPresented: $showSettings) { VoiceSettingsView().presentationDetents([.medium, .large]) }
            .photosPicker(isPresented: $showLibrary, selection: $pickedItems, maxSelectionCount: CompanionClient.maxImages, matching: .images)
            .onChange(of: pickedItems) { _, items in
                guard !items.isEmpty else { return }
                pickedItems = []
                Task {
                    for it in items {
                        if let d = try? await it.loadTransferable(type: Data.self), let img = UIImage(data: d) { addPhoto(img) }
                    }
                }
            }
            .fullScreenCover(isPresented: $showCamera) { CameraPicker { img in showCamera = false; if let img { addPhoto(img) } }.ignoresSafeArea() }
            .onDisappear { Task { await voice.stopAll() } }
        }
    }

    private var header: some View {
        HStack(spacing: 8) {
            StatusDot(kind: model.link.dot, pulsing: model.link == .connecting)
            Text(model.link.isOnline ? (model.macName.map { "Connected as \($0)" } ?? "Connected") : model.link.title).font(.footnote).foregroundStyle(PhoneTheme.muted)
            Spacer()
            if voice.phase == .listening {
                Label("Mic on", systemImage: "mic.fill").font(.caption.weight(.semibold)).foregroundStyle(PhoneTheme.bad)
                    .padding(.horizontal, 8).padding(.vertical, 4).background(PhoneTheme.bad.opacity(0.15), in: Capsule())
                    .transition(.scale.combined(with: .opacity))
            }
            Text(model.activeAgent?.name ?? model.activeModel?.id ?? "No model").font(.caption).lineLimit(1)
                .padding(.horizontal, 8).padding(.vertical, 4).background(PhoneTheme.raised, in: Capsule()).foregroundStyle(PhoneTheme.text)
        }
        .animation(PhoneTheme.spring, value: voice.phase)
        .padding(.top, 6)
    }

    private var stateLine: String {
        switch voice.phase {
        case .idle: voice.continuous ? "Tap the orb to start talking" : "Hold the button and speak"
        case .listening: "Listening…"
        case .transcribing: "Turning your words into text…"
        case .thinking: "Thinking…"
        case .speaking: "Speaking. Tap the orb to interrupt."
        }
    }

    @ViewBuilder private var transcript: some View {
        VStack(spacing: 8) {
            if !voice.partial.isEmpty { Text(voice.partial).foregroundStyle(PhoneTheme.text) }
            else if !voice.lastHeard.isEmpty, voice.phase != .idle { Text("“\(voice.lastHeard)”").foregroundStyle(PhoneTheme.muted) }
            if voice.phase == .thinking || voice.phase == .speaking, let reply = model.current.messages.last, reply.role == "assistant", !reply.content.isEmpty {
                ScrollView { Text(LocalizedStringKey(reply.content)).foregroundStyle(PhoneTheme.text.opacity(0.9)).frame(maxWidth: .infinity, alignment: .leading) }
                    .frame(maxHeight: 160).padding(12).background(PhoneTheme.surface.opacity(0.7), in: RoundedRectangle(cornerRadius: 14))
            }
            if let e = voice.error ?? model.error { Text(e).font(.footnote).foregroundStyle(PhoneTheme.bad) }
            else if let n = voice.notice { Text(n).font(.footnote).foregroundStyle(PhoneTheme.warn) }
        }
        .multilineTextAlignment(.center).font(.callout)
        .frame(minHeight: 60)
        .animation(.easeInOut(duration: 0.2), value: voice.partial)
    }

    /// Photos waiting to go with the next spoken question.
    private var photoStrip: some View {
        HStack(spacing: 8) {
            ForEach(model.pendingPhotos) { a in
                if let b = a.imageBase64, let d = Data(base64Encoded: b), let img = UIImage(data: d) {
                    Image(uiImage: img).resizable().scaledToFill().frame(width: 52, height: 52).clipShape(RoundedRectangle(cornerRadius: 10))
                        .overlay(alignment: .topTrailing) {
                            Button { model.pendingPhotos.removeAll { $0.id == a.id } } label: {
                                Image(systemName: "xmark.circle.fill").font(.callout).foregroundStyle(.white, .black.opacity(0.6))
                            }.offset(x: 6, y: -6).accessibilityLabel("Remove photo")
                        }
                }
            }
            Text("Ask about \(model.pendingPhotos.count == 1 ? "this photo" : "these photos")").font(.caption).foregroundStyle(PhoneTheme.muted)
            Spacer(minLength: 0)
        }
        .transition(.move(edge: .bottom).combined(with: .opacity))
    }

    private func addPhoto(_ img: UIImage) {
        guard model.pendingPhotos.count < CompanionClient.maxImages else { return }
        Task {                                              // with the text read from it, for Mac models that can't see pictures
            guard let a = await PhotoAttach.read(img), model.pendingPhotos.count < CompanionClient.maxImages else { return }
            withAnimation(PhoneTheme.spring) { model.pendingPhotos.append(a) }
        }
    }

    private var controls: some View {
        HStack(spacing: 20) {
            Menu {
                Button { showCamera = true } label: { Label("Take photo", systemImage: "camera") }
                    .disabled(!UIImagePickerController.isSourceTypeAvailable(.camera))
                Button { showLibrary = true } label: { Label("Choose from library", systemImage: "photo.on.rectangle") }
            } label: { circle(model.pendingPhotos.isEmpty ? "camera" : "camera.fill", model.pendingPhotos.isEmpty ? PhoneTheme.raised : PhoneTheme.accent.opacity(0.35)) }
                .disabled(model.pendingPhotos.count >= CompanionClient.maxImages)
                .accessibilityLabel("Add a photo to your question")
            Button { Task { await voice.stopAll() } } label: { circle("stop.fill", PhoneTheme.raised) }
                .disabled(!voice.isActive).opacity(voice.isActive ? 1 : 0.4).accessibilityLabel("Stop")
            // Push-to-talk: press and hold to record, release to send.
            ZStack {
                Circle().fill(holding ? PhoneTheme.bad : PhoneTheme.accent).frame(width: 84, height: 84)
                    .shadow(color: (holding ? PhoneTheme.bad : PhoneTheme.accent).opacity(0.5), radius: holding ? 20 : 10)
                Image(systemName: holding ? "waveform" : "mic.fill").font(.system(size: 30, weight: .semibold)).foregroundStyle(.white)
                    .symbolEffect(.variableColor.iterative, isActive: holding)
            }
            .scaleEffect(holding ? 1.1 : 1).animation(PhoneTheme.spring, value: holding)
            .gesture(DragGesture(minimumDistance: 0)
                .onChanged { _ in if !holding { holding = true; UIImpactFeedbackGenerator(style: .medium).impactOccurred(); Task { await voice.startListening() } } }
                .onEnded { _ in holding = false; Task { await voice.stopListening() } })
            .accessibilityLabel("Hold to talk")
            .accessibilityAction { Task { voice.phase == .listening ? await voice.stopListening() : await voice.startListening(handsFree: true) } }
            Button { voice.continuous.toggle() } label: { circle(voice.continuous ? "infinity.circle.fill" : "infinity", voice.continuous ? PhoneTheme.accent.opacity(0.35) : PhoneTheme.raised) }
                .accessibilityLabel(voice.continuous ? "Hands-free conversation on" : "Hands-free conversation off")
        }
    }

    private func circle(_ symbol: String, _ bg: Color) -> some View {
        Image(systemName: symbol).font(.title3).foregroundStyle(PhoneTheme.text).frame(width: 54, height: 54).background(bg, in: Circle())
    }

    private func tapOrb() {
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
        Task {
            switch voice.phase {
            case .idle: await voice.startListening(handsFree: true)
            case .listening: await voice.stopListening()
            case .speaking, .thinking: voice.interrupt()
            case .transcribing: break
            }
        }
    }
}

struct VoiceSettingsView: View {
    @Environment(PhoneModel.self) private var model
    @Environment(VoiceController.self) private var voice
    @Environment(\.dismiss) private var dismiss
    @State private var preview = AVSpeechSynthesizer()

    var body: some View {
        @Bindable var v = voice
        NavigationStack {
            Form {
                Section {
                    Picker("Speech to text", selection: $v.stt) { ForEach(VoiceController.STT.allCases) { Text($0.title).tag($0) } }
                    if voice.stt == .mac && model.voiceStatus?.stt.macReady != true {
                        Text("The Mac has no Whisper or Parakeet installed (Mac: Settings → Voice), so the iPhone listens instead.").font(.footnote).foregroundStyle(PhoneTheme.warn)
                    }
                } footer: { Text("On this iPhone uses Apple's on-device recognition. On the Mac sends the recording to your Mac's Whisper, which deletes it right after.") }
                Section("Spoken replies") {
                    Picker("Voice", selection: $v.tts) { ForEach(VoiceController.TTS.allCases) { Text($0.title).tag($0) } }
                    if voice.tts == .mac && model.voiceStatus?.tts.macReady != true {
                        Text("The Mac has no Piper voice ready, so the iPhone's voice is used.").font(.footnote).foregroundStyle(PhoneTheme.warn)
                    }
                    if voice.tts == .phone {
                        Picker("iPhone voice", selection: Binding(get: { voice.voiceID ?? "" }, set: { voice.voiceID = $0.isEmpty ? nil : $0 })) {
                            Text("Default").tag("")
                            ForEach(VoiceController.voices, id: \.identifier) { vc in
                                Text(vc.name + (vc.quality == .premium ? " (Premium)" : vc.quality == .enhanced ? " (Enhanced)" : "")).tag(vc.identifier)
                            }
                        }
                        VStack(alignment: .leading) {
                            Text("Speed")
                            Slider(value: $v.rate, in: Double(AVSpeechUtteranceMinimumSpeechRate)...Double(AVSpeechUtteranceMaximumSpeechRate) * 0.75)
                        }
                        Button("Try this voice") {
                            let u = AVSpeechUtterance(string: "Hi, I'm ArjunOS. This is how I sound."); u.rate = Float(voice.rate)
                            u.voice = voice.voiceID.flatMap { AVSpeechSynthesisVoice(identifier: $0) }
                            preview.stopSpeaking(at: .immediate); preview.speak(u)
                        }
                    }
                }
                Section {
                    Toggle("Hands-free conversation", isOn: $v.continuous)
                } footer: { Text("After each spoken reply ArjunOS listens again, and sends when you pause. Tap the orb or the stop button to end. More voices: iPhone Settings → Accessibility → Spoken Content → Voices.") }
            }
            .navigationTitle("Voice settings").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
        }
    }
}

/// Photos for the Mac: at most 1280 px on the long side, JPEG, so a question with a picture stays quick to send.
enum PhotoAttach {
    static func attachment(_ image: UIImage, maxSide: CGFloat = 1280) -> Attachment? {
        let scale = min(1, maxSide / max(image.size.width, image.size.height))
        let size = CGSize(width: (image.size.width * scale).rounded(), height: (image.size.height * scale).rounded())
        let fmt = UIGraphicsImageRendererFormat.default(); fmt.scale = 1
        let small = UIGraphicsImageRenderer(size: size, format: fmt).image { _ in image.draw(in: CGRect(origin: .zero, size: size)) }
        guard let jpg = small.jpegData(compressionQuality: 0.72) else { return nil }
        return Attachment(name: "Photo.jpg", kind: "image", bytes: jpg.count, imageBase64: jpg.base64EncodedString())
    }
}

/// The camera, for "what is this?" questions in voice mode.
struct CameraPicker: UIViewControllerRepresentable {
    let done: (UIImage?) -> Void
    func makeUIViewController(context: Context) -> UIImagePickerController {
        let p = UIImagePickerController(); p.sourceType = .camera; p.delegate = context.coordinator; return p
    }
    func updateUIViewController(_ vc: UIImagePickerController, context: Context) {}
    func makeCoordinator() -> Coordinator { Coordinator(done) }
    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let done: (UIImage?) -> Void
        init(_ done: @escaping (UIImage?) -> Void) { self.done = done }
        func imagePickerController(_ picker: UIImagePickerController, didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            done(info[.originalImage] as? UIImage)
        }
        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) { done(nil) }
    }
}
