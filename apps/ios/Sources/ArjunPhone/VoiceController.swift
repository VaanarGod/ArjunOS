// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import AVFoundation
import Speech
import JarvisCore

/// Voice conversations with ArjunOS: push-to-talk or hands-free, speech to text and spoken replies.
/// Reuses what already exists: the Mac's own Whisper / Parakeet and Piper voice (through the companion server) when the Mac
/// has them, and Apple's on-device recognition and voices on the iPhone otherwise. No audio leaves your devices.
@MainActor @Observable
final class VoiceController: NSObject {
    enum Phase: Equatable { case idle, listening, transcribing, thinking, speaking }
    enum STT: String, CaseIterable, Identifiable { case phone, mac; var id: String { rawValue }
        var title: String { self == .phone ? "On this iPhone" : "On the Mac (Whisper)" } }
    enum TTS: String, CaseIterable, Identifiable { case phone, mac, off; var id: String { rawValue }
        var title: String { switch self { case .phone: "iPhone voice"; case .mac: "Mac voice"; case .off: "Don't speak" } } }

    var phase: Phase = .idle
    var level: Double = 0                 // 0…1 microphone (or speaking) loudness, drives the orb
    var partial = ""                      // live words while listening
    var lastHeard = ""
    var error: String?
    var notice: String?

    // settings (kept on the phone)
    var stt: STT { didSet { d.set(stt.rawValue, forKey: "voice.stt") } }
    var tts: TTS { didSet { d.set(tts.rawValue, forKey: "voice.tts") } }
    var voiceID: String? { didSet { d.set(voiceID, forKey: "voice.id") } }
    var rate: Double { didSet { d.set(rate, forKey: "voice.rate") } }
    var continuous: Bool { didSet { d.set(continuous, forKey: "voice.continuous") } }

    weak var model: PhoneModel?
    private let d = UserDefaults.standard
    private let engine = AVAudioEngine()
    private let synth = AVSpeechSynthesizer()
    private var player: AVAudioPlayer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var pcm = Data()                       // 16 kHz mono 16-bit, for the Mac's Whisper
    private var converter: AVAudioConverter?
    private var heardSpeech = false
    private var quietSince: Date?
    private var speakTicker: Task<Void, Never>?
    private var handsFree = false                  // this turn started hands-free (tap), so stop on silence

    override init() {
        stt = STT(rawValue: UserDefaults.standard.string(forKey: "voice.stt") ?? "") ?? .phone
        tts = TTS(rawValue: UserDefaults.standard.string(forKey: "voice.tts") ?? "") ?? .mac           // the Mac's voice (Jarvis); the iPhone's when the Mac can't
        voiceID = UserDefaults.standard.string(forKey: "voice.id")
        rate = UserDefaults.standard.object(forKey: "voice.rate") as? Double ?? Double(AVSpeechUtteranceDefaultSpeechRate)
        continuous = UserDefaults.standard.bool(forKey: "voice.continuous")
        super.init()
        synth.delegate = self
    }

    static var voices: [AVSpeechSynthesisVoice] {
        let lang = Locale.current.language.languageCode?.identifier ?? "en"
        return AVSpeechSynthesisVoice.speechVoices().filter { $0.language.hasPrefix(lang) }
            .sorted { ($0.quality.rawValue, $0.name) > ($1.quality.rawValue, $1.name) }
    }

    var isActive: Bool { phase != .idle }

    // MARK: listening
    /// Push-to-talk: press starts, release sends. `handsFree` (a tap) stops by itself after a pause in speech.
    func startListening(handsFree: Bool = false) async {
        guard phase == .idle || phase == .speaking else { return }
        interrupt()
        error = nil; notice = nil; partial = ""; pcm = Data(); heardSpeech = false; quietSince = nil
        self.handsFree = handsFree
        guard await AVAudioApplication.requestRecordPermission() else { error = "Allow the microphone in Settings → ArjunOS."; return }
        var useMac = stt == .mac && model?.voiceStatus?.stt.macReady == true && model?.link.isOnline == true
        if stt == .mac && !useMac { notice = "The Mac's Whisper isn't available right now, so this iPhone is listening." }
        var recognizer: SFSpeechRecognizer?
        if !useMac {
            let auth: SFSpeechRecognizerAuthorizationStatus = await withCheckedContinuation { c in SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0) } }
            guard auth == .authorized else { error = "Allow speech recognition in Settings → ArjunOS."; return }
            recognizer = SFSpeechRecognizer()
            if recognizer?.supportsOnDeviceRecognition != true {
                if model?.voiceStatus?.stt.macReady == true && model?.link.isOnline == true { useMac = true; recognizer = nil }
                else { error = "This iPhone can't recognise speech on-device for your language."; return }
            }
        }
        do {
            let s = AVAudioSession.sharedInstance()
            try s.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothHFP, .duckOthers])
            try s.setActive(true, options: .notifyOthersOnDeactivation)
        } catch { self.error = error.localizedDescription; return }

        let input = engine.inputNode
        let fmt = input.outputFormat(forBus: 0)
        let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16_000, channels: 1, interleaved: true)!
        converter = useMac ? AVAudioConverter(from: fmt, to: target) : nil
        if let rec = recognizer {
            let req = SFSpeechAudioBufferRecognitionRequest(); req.requiresOnDeviceRecognition = true; req.shouldReportPartialResults = true
            request = req
            task = rec.recognitionTask(with: req) { [weak self] r, _ in
                guard let r else { return }
                let t = r.bestTranscription.formattedString
                Task { @MainActor in self?.partial = t }
            }
        }
        let conv = converter, req = request
        input.installTap(onBus: 0, bufferSize: 1024, format: fmt) { [weak self] buf, _ in
            req?.append(buf)
            let lvl = Self.rms(buf)
            var chunk: Data?
            if let conv, let out = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: AVAudioFrameCount(Double(buf.frameLength) * 16_000 / fmt.sampleRate) + 32) {
                var fed = false
                conv.convert(to: out, error: nil) { _, st in
                    if fed { st.pointee = .noDataNow; return nil }
                    fed = true; st.pointee = .haveData; return buf
                }
                if let p = out.int16ChannelData { chunk = Data(bytes: p[0], count: Int(out.frameLength) * 2) }
            }
            Task { @MainActor in self?.heard(level: lvl, chunk: chunk) }
        }
        do { engine.prepare(); try engine.start() } catch { self.error = error.localizedDescription; input.removeTap(onBus: 0); return }
        withAnimation(PhoneTheme.spring) { phase = .listening }
    }

    nonisolated private static func rms(_ b: AVAudioPCMBuffer) -> Double {
        guard let ch = b.floatChannelData, b.frameLength > 0 else { return 0 }
        let n = Int(b.frameLength); var sum: Float = 0
        for i in 0..<n { let v = ch[0][i]; sum += v * v }
        let db = 20 * log10(max(sqrt(sum / Float(n)), 0.000_01))
        return Double(min(1, max(0, (db + 50) / 40)))            // -50 dB … -10 dB → 0 … 1
    }

    private func heard(level l: Double, chunk: Data?) {
        guard phase == .listening else { return }
        level = level * 0.6 + l * 0.4
        if let chunk { pcm.append(chunk); if pcm.count > 7_000_000 { Task { await stopListening() } } }
        guard handsFree || continuous else { return }
        if l > 0.42 { heardSpeech = true; quietSince = nil }
        else if heardSpeech {
            if quietSince == nil { quietSince = Date() }
            else if Date().timeIntervalSince(quietSince!) > 1.3 { Task { await stopListening() } }
        }
    }

    /// Stops the microphone and sends what was said.
    func stopListening(send: Bool = true) async {
        guard phase == .listening else { return }
        engine.stop(); engine.inputNode.removeTap(onBus: 0); request?.endAudio()
        level = 0
        let usedMac = converter != nil
        converter = nil
        if usedMac {
            phase = .transcribing
            let wav = Self.wav(pcm); pcm = Data()
            guard send, wav.count > 8_000, let c = model?.client else { phase = .idle; task = nil; request = nil; return }
            do { finish(with: try await c.transcribe(wav: wav).text, send: send) }
            catch { self.error = error.localizedDescription; phase = .idle }
        } else {
            try? await Task.sleep(for: .milliseconds(350))         // let the last words arrive
            task?.cancel(); task = nil; request = nil
            finish(with: partial, send: send)
        }
    }

    func cancelListening() async { await stopListening(send: false); phase = .idle; partial = "" }

    private func finish(with text: String, send: Bool) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        partial = ""
        guard send, !t.isEmpty, let model else {
            phase = .idle
            if send && t.isEmpty { notice = "I didn't catch that." }
            return
        }
        lastHeard = t
        withAnimation(PhoneTheme.spring) { phase = .thinking }
        resetSpeech()
        model.send(t, voice: true)
        if !model.streaming { phase = .idle }                       // send refused (no model, not paired): error is on the model
    }

    /// The reply so far, while it streams: finished sentences are spoken straight away.
    func replyGrew(_ text: String) {
        guard phase == .thinking || phase == .speaking, tts != .off, !replyDone else { return }
        queue(from: text, final: false)
    }

    /// The model finished a reply.
    func replied(_ text: String) {
        guard phase == .thinking || phase == .speaking else { return }
        guard tts != .off else { afterSpeaking(); return }
        queue(from: text, final: true)
    }

    // MARK: speaking
    // A reply is spoken piece by piece: while one piece plays, the next one is being made on the Mac.
    private var pieces: [String] = []
    private var queuedUpTo = 0                       // characters of the reply already queued
    private var replyDone = false
    private var pumpTask: Task<Void, Never>?
    private var pieceDone: CheckedContinuation<Void, Never>?
    private var macFailed = false                    // the Mac's voice failed during this reply: the rest is spoken here

    /// Speaks a whole text (for example a saved answer).
    func speak(_ text: String) {
        guard tts != .off, !Self.plain(text).isEmpty else { afterSpeaking(); return }
        interruptSpeech(); resetSpeech()
        queue(from: text, final: true)
    }

    private func resetSpeech() { pieces = []; queuedUpTo = 0; replyDone = false; macFailed = false }

    private func queue(from text: String, final: Bool) {
        while let next = VoicePlan.readyPiece(text, from: queuedUpTo, final: final) {
            queuedUpTo = next.end
            let plain = Self.plain(next.text)
            if !plain.isEmpty { pieces.append(plain) }
            if final { break }
        }
        if final { replyDone = true }
        if !pieces.isEmpty || replyDone { pump() }
    }

    private var pumpGeneration = 0
    private func pump() {
        guard pumpTask == nil else { return }
        pumpGeneration += 1; let gen = pumpGeneration
        pumpTask = Task { [weak self] in
            await self?.runPump()
            if self?.pumpGeneration == gen { self?.pumpTask = nil }          // a newer reply may have started meanwhile
        }
    }

    private func speakOnPhone(_ text: String) {
        try? AVAudioSession.sharedInstance().setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothHFP, .duckOthers])
        try? AVAudioSession.sharedInstance().setActive(true)
        let u = AVSpeechUtterance(string: text)
        u.rate = Float(rate)
        u.voice = voiceID.flatMap { AVSpeechSynthesisVoice(identifier: $0) } ?? AVSpeechSynthesisVoice(language: Locale.current.identifier)
        synth.speak(u)
    }

    private func runPump() async {
        var ahead: (String, Task<Data, Error>)?
        while !Task.isCancelled {
            guard !pieces.isEmpty else {
                if replyDone { if phase == .speaking || phase == .thinking { afterSpeaking() }; return }
                try? await Task.sleep(for: .milliseconds(80)); continue          // more of the reply is still arriving
            }
            let piece = pieces.removeFirst()
            if phase != .speaking { withAnimation(PhoneTheme.spring) { phase = .speaking }; startSpeakTicker() }
            let mac = tts == .mac && !macFailed && model?.voiceStatus?.tts.macReady == true && model?.client != nil
            if mac, let c = model?.client {
                let job = ahead?.0 == piece ? ahead!.1 : Task { try await c.speak(piece) }
                ahead = nil
                do {
                    let wav = try await job.value
                    if Task.isCancelled { return }
                    if let nextPiece = pieces.first { ahead = (nextPiece, Task { try await c.speak(nextPiece) }) }
                    try AVAudioSession.sharedInstance().setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothHFP])
                    let p = try AVAudioPlayer(data: wav); p.delegate = self; p.isMeteringEnabled = true
                    await withCheckedContinuation { k in pieceDone = k; player = p; p.play() }
                    player = nil
                    continue
                } catch {
                    if Task.isCancelled { return }
                    macFailed = true; ahead?.1.cancel(); ahead = nil
                    notice = "The Mac's voice isn't available, so this iPhone is speaking."
                }
            }
            await withCheckedContinuation { k in pieceDone = k; speakOnPhone(piece) }
        }
    }

    private func startSpeakTicker() {
        speakTicker?.cancel()
        speakTicker = Task { [weak self] in                         // only while speaking: a soft pulse for the orb
            var t = 0.0
            while !Task.isCancelled, let self, self.phase == .speaking {
                if let p = self.player, p.isPlaying { p.updateMeters(); self.level = Double(max(0, (p.averagePower(forChannel: 0) + 50) / 50)) }
                else { t += 0.12; self.level = 0.35 + 0.25 * abs(sin(t * 2.3)) * (0.6 + 0.4 * sin(t * 0.7)) }
                try? await Task.sleep(for: .milliseconds(60))
            }
        }
    }

    private func interruptSpeech() {
        pumpTask?.cancel(); pumpTask = nil; pieces = []; replyDone = true
        if synth.isSpeaking { synth.stopSpeaking(at: .immediate) }
        player?.stop(); player = nil
        if let k = pieceDone { pieceDone = nil; k.resume() }
        speakTicker?.cancel(); speakTicker = nil
    }

    /// Stops talking and any answer still arriving. Used by the stop button and by tapping the orb.
    func interrupt() {
        interruptSpeech()
        if phase == .thinking { model?.stop() }
        if phase == .speaking || phase == .thinking { phase = .idle; level = 0 }
    }

    private func afterSpeaking() {
        speakTicker?.cancel(); speakTicker = nil
        level = 0; phase = .idle
        if continuous { Task { try? await Task.sleep(for: .milliseconds(300)); if phase == .idle && continuous { await startListening(handsFree: true) } } }
    }

    /// Turns hands-free mode off and stops everything.
    func stopAll() async {
        interrupt()
        if phase == .listening { await cancelListening() }
        phase = .idle
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    // MARK: helpers
    static func wav(_ pcm: Data, rate: Int = 16_000) -> Data {
        var d = Data()
        func u32(_ v: UInt32) { var x = v.littleEndian; d.append(Data(bytes: &x, count: 4)) }
        func u16(_ v: UInt16) { var x = v.littleEndian; d.append(Data(bytes: &x, count: 2)) }
        d.append("RIFF".data(using: .ascii)!); u32(UInt32(36 + pcm.count)); d.append("WAVE".data(using: .ascii)!)
        d.append("fmt ".data(using: .ascii)!); u32(16); u16(1); u16(1); u32(UInt32(rate)); u32(UInt32(rate * 2)); u16(2); u16(16)
        d.append("data".data(using: .ascii)!); u32(UInt32(pcm.count)); d.append(pcm)
        return d
    }

    /// Markdown → plain words for speaking (no code blocks, links read as their text).
    static func plain(_ md: String) -> String {
        var s = md.replacingOccurrences(of: "```[\\s\\S]*?```", with: " (code shown on screen) ", options: .regularExpression)
        s = s.replacingOccurrences(of: "\\[([^\\]]+)\\]\\([^)]*\\)", with: "$1", options: .regularExpression)
        s = s.replacingOccurrences(of: "[*_`#>|]+", with: "", options: .regularExpression)
        return s.replacingOccurrences(of: "\\s+", with: " ", options: .regularExpression).trimmingCharacters(in: .whitespaces)
    }
}

extension VoiceController: AVSpeechSynthesizerDelegate, AVAudioPlayerDelegate {
    nonisolated func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
        Task { @MainActor in if let k = self.pieceDone, !self.synth.isSpeaking { self.pieceDone = nil; k.resume() } }
    }
    nonisolated func audioPlayerDidFinishPlaying(_ p: AVAudioPlayer, successfully: Bool) {
        Task { @MainActor in if let k = self.pieceDone { self.pieceDone = nil; k.resume() } }
    }
}
