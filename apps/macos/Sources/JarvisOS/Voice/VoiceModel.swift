import SwiftUI
import AVFoundation
import Speech
import JarvisCore

/// Push-to-talk and spoken replies. Audio is recorded to a private temporary WAV, transcribed by a local engine in the bridge
/// (Whisper / NVIDIA Parakeet) or by Apple's on-device recogniser, and deleted straight away. Nothing is recorded unless you hold the mic.
@MainActor @Observable
final class VoiceModel: NSObject {
    enum Phase: Equatable { case idle, recording, transcribing, failed(String) }
    var status: VoiceStatus?
    var phase: Phase = .idle
    var level: Float = 0                        // input meter while recording (0...1)
    var speaking = false
    var lastTranscript: TranscriptResult?
    var speakNote: String?                      // why the last reply was spoken with an Apple voice instead of the local one
    var previewing: String?                     // the Kokoro voice being previewed

    @ObservationIgnored private weak var app: AppModel?
    @ObservationIgnored private var recorder: AVAudioRecorder?
    @ObservationIgnored private var meterTask: Task<Void, Never>?
    @ObservationIgnored private var player: AVAudioPlayer?
    @ObservationIgnored private var speakTask: Task<Void, Never>?           // the piece-by-piece reply being spoken
    @ObservationIgnored private var pieceDone: CheckedContinuation<Void, Never>?
    @ObservationIgnored private let synth = AVSpeechSynthesizer()
    @ObservationIgnored private var fileURL: URL?

    static let declinedKey = "voiceDeclinedDownload"
    var declinedDownload: Bool {
        get { UserDefaults.standard.bool(forKey: Self.declinedKey) }
        set { UserDefaults.standard.set(newValue, forKey: Self.declinedKey) }
    }
    /// The packaged app carries the microphone and speech-recognition usage strings; a `swift run` build does not, and macOS would stop it.
    nonisolated static var canUseMic: Bool { Bundle.main.object(forInfoDictionaryKey: "NSMicrophoneUsageDescription") != nil }

    func attach(_ app: AppModel) { self.app = app }

    func refresh() async { status = try? await app?.bridge?.voiceStatus() }

    // MARK: push-to-talk

    /// Mic pressed. Returns false when it showed a download offer instead of recording.
    @discardableResult
    func begin() async -> Bool {
        guard phase != .recording else { return true }
        guard Self.canUseMic else { phase = .failed("This development build can't use the microphone. Use the packaged app."); return false }
        await refresh()
        if case .offer(let ids) = VoicePlan.onPress(status, declinedDownload: declinedDownload) { offerDownloads(ids); return false }
        guard await AVCaptureDevice.requestAccess(for: .audio) else {
            phase = .failed("Microphone access is off for ArjunOS. Turn it on in System Settings → Privacy & Security → Microphone."); return false
        }
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("arjun-ptt-\(UUID().uuidString).wav")
        let settings: [String: Any] = [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16_000, AVNumberOfChannelsKey: 1,
                                       AVLinearPCMBitDepthKey: 16, AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false]
        do {
            let r = try AVAudioRecorder(url: url, settings: settings)
            r.isMeteringEnabled = true
            guard r.record(forDuration: 600) else { phase = .failed("The microphone couldn't start."); return false }
            recorder = r; fileURL = url; phase = .recording
            stopSpeaking()
            meterTask = Task { [weak self] in
                while !Task.isCancelled, let self, let r = self.recorder {
                    r.updateMeters(); self.level = max(0, min(1, (r.averagePower(forChannel: 0) + 50) / 50))
                    try? await Task.sleep(for: .milliseconds(80))
                }
            }
            return true
        } catch { phase = .failed("The microphone couldn't start: \(error.localizedDescription)"); return false }
    }

    /// Mic released: transcribe and hand back the text (nil when nothing was understood).
    func end() async -> String? {
        guard phase == .recording, let r = recorder, let url = fileURL else { return nil }
        r.stop(); meterTask?.cancel(); recorder = nil; level = 0
        phase = .transcribing
        defer { try? FileManager.default.removeItem(at: url); fileURL = nil }
        guard r.currentTime >= 0 else { phase = .idle; return nil }
        let plan = VoicePlan.onPress(status, declinedDownload: true)
        do {
            let text: String
            switch plan {
            case .bridge(let engine):
                guard let c = app?.bridge else { throw BridgeError.notRunning }
                let data = try Data(contentsOf: url)
                let t = try await c.transcribe(wav: data, engine: engine); lastTranscript = t; text = t.text
            default:
                text = try await appleTranscribe(url)
                lastTranscript = TranscriptResult(text: text, engine: "apple", via: "macOS", seconds: 0)
            }
            phase = .idle
            let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
            return clean.isEmpty || clean == "[BLANK_AUDIO]" ? nil : clean
        } catch {
            phase = .failed(error.localizedDescription); return nil
        }
    }

    func cancel() { recorder?.stop(); meterTask?.cancel(); recorder = nil; if let u = fileURL { try? FileManager.default.removeItem(at: u) }; fileURL = nil; phase = .idle }

    private func appleTranscribe(_ url: URL) async throws -> String {
        let auth: SFSpeechRecognizerAuthorizationStatus = await withCheckedContinuation { c in SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0) } }
        guard auth == .authorized else { throw NSError(domain: "Voice", code: 1, userInfo: [NSLocalizedDescriptionKey: "Speech recognition is off for ArjunOS (System Settings → Privacy & Security → Speech Recognition)."]) }
        guard let rec = SFSpeechRecognizer(), rec.isAvailable else { throw NSError(domain: "Voice", code: 2, userInfo: [NSLocalizedDescriptionKey: "Apple speech recognition isn't available right now."]) }
        let req = SFSpeechURLRecognitionRequest(url: url)
        if rec.supportsOnDeviceRecognition { req.requiresOnDeviceRecognition = true }     // never sent to Apple's servers when the Mac can do it locally
        else { throw NSError(domain: "Voice", code: 3, userInfo: [NSLocalizedDescriptionKey: "This Mac can't recognise speech on-device for your language. Download Whisper in Settings → Voice."]) }
        return try await withCheckedThrowingContinuation { c in
            var done = false
            rec.recognitionTask(with: req) { result, error in
                if done { return }
                if let error { done = true; c.resume(throwing: error); return }
                if let result, result.isFinal { done = true; c.resume(returning: result.bestTranscription.formattedString) }
            }
        }
    }

    /// Asks for the downloads one after another (each one has its own consent), then refreshes.
    func offerDownloads(_ ids: [String]) {
        guard let app, let first = ids.first else { return }
        let rest = Array(ids.dropFirst())
        Task {
            await app.downloads.offer(first, then: { [weak self] in
                await self?.refresh()
                if !rest.isEmpty { self?.offerDownloads(rest) }
            }, declined: { [weak self] in self?.declinedDownload = true })        // "Not now": Apple's on-device speech is used
        }
    }

    // MARK: spoken replies

    func speak(_ markdown: String) async {
        let text = VoicePlan.speakable(markdown)
        guard !text.isEmpty else { return }
        stopSpeaking()
        await refresh()                                                    // a voice downloaded or chosen since the last look is used straight away
        let local = status?.tts.active ?? "apple"
        speaking = true
        if local != "apple", let c = app?.bridge {
            let parts = VoicePlan.chunks(text)
            speakTask = Task { [weak self] in await self?.speakPieces(parts, with: c, engine: local) }
            return
        }
        speakWithApple(text)
    }

    /// Plays the pieces in order, making the next one while the current one plays. Any failure hands the rest to an Apple voice.
    private func speakPieces(_ parts: [String], with c: BridgeClient, engine: String) async {
        var next: Task<Data, Error>? = parts.first.map { p in Task { try await c.speak(p) } }
        for i in parts.indices {
            guard let job = next else { break }
            let wav: Data, p: AVAudioPlayer
            do { wav = try await job.value; p = try AVAudioPlayer(data: wav) } catch {
                if Task.isCancelled { return }
                speakNote = "The \(engine.capitalized) voice didn't work (\(error.localizedDescription)), so an Apple voice read this instead."
                speakWithApple(parts[i...].joined(separator: " ")); return
            }
            if Task.isCancelled { return }
            next = i + 1 < parts.count ? Task { try await c.speak(parts[i + 1]) } : nil
            speakNote = nil
            await withCheckedContinuation { k in pieceDone = k; player = p; p.delegate = self; p.play() }
            if Task.isCancelled { next?.cancel(); return }
        }
        player = nil; speaking = false
    }

    private func speakWithApple(_ text: String) {
        let u = AVSpeechUtterance(string: text); u.rate = AVSpeechUtteranceDefaultSpeechRate
        synth.delegate = self; speaking = true; synth.speak(u)
    }
    /// Plays a short sample of one Kokoro voice (Settings → Voice); a second press stops it.
    func preview(_ voice: String, text: String) async {
        let again = previewing == voice
        stopSpeaking()
        guard !again, let c = app?.bridge else { return }
        previewing = voice
        do {
            let p = try AVAudioPlayer(data: try await c.speak(text, voice: voice))
            guard previewing == voice else { return }
            player = p; p.delegate = self; speaking = true; speakNote = nil; p.play()
        } catch { previewing = nil; speakNote = "Couldn't play that voice: \(error.localizedDescription)" }
    }
    func stopSpeaking() {
        speakTask?.cancel(); speakTask = nil
        player?.stop(); player = nil
        if let k = pieceDone { pieceDone = nil; k.resume() }
        if synth.isSpeaking { synth.stopSpeaking(at: .immediate) }
        speaking = false; previewing = nil
    }

    func setEngines(stt: String? = nil, tts: String? = nil, speakReplies: Bool? = nil, whisperModel: String? = nil,
                    kokoroVoice: String? = nil, kokoroList: [String]? = nil, speed: Double? = nil) async {
        if stt == "apple" { declinedDownload = true }
        _ = try? await app?.bridge?.updateVoiceSettings(stt: stt, tts: tts, speakReplies: speakReplies, whisperModel: whisperModel,
                                                         kokoroVoice: kokoroVoice, kokoroList: kokoroList, speed: speed)
        await refresh()
    }
}

extension VoiceModel: AVAudioPlayerDelegate, AVSpeechSynthesizerDelegate {
    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor in
            if let k = self.pieceDone { self.pieceDone = nil; k.resume() }          // a reply piece ended: the loop plays the next one
            else { self.speaking = false; self.previewing = nil }
        }
    }
    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) { Task { @MainActor in self.speaking = false } }
}
