// SPDX-License-Identifier: Apache-2.0
// Custom wake phrase and live hands-free conversation, on top of the existing voice module. The wake-phrase matching is a
// Swift port of Dodaios dodaios/speech/wake_phrase.py (see JarvisCore/Studio/WakePhrase.swift); listening uses Apple's
// ON-DEVICE speech recognizer only (requiresOnDeviceRecognition), so no audio or text leaves the Mac. Opt-in.
import SwiftUI
import AVFoundation
import Speech
import AppKit
import JarvisCore

@MainActor @Observable
final class HandsFree {
    static let shared = HandsFree()
    enum Phase: Equatable { case off, listening, command, thinking, speaking, failed(String) }
    var phase: Phase = .off
    var heard = ""

    static let enabledKey = "handsFreeWakeEnabled", phraseKey = "handsFreeWakePhrase", conversationKey = "handsFreeConversation"
    var enabled: Bool { get { UserDefaults.standard.bool(forKey: Self.enabledKey) } set { UserDefaults.standard.set(newValue, forKey: Self.enabledKey) } }
    var phrase: String { get { UserDefaults.standard.string(forKey: Self.phraseKey) ?? "Hey Arjun" } set { UserDefaults.standard.set(newValue, forKey: Self.phraseKey) } }
    /// After an answer, keep listening for a follow-up without the wake phrase, until you say "stop listening" or stay quiet.
    var conversation: Bool { get { UserDefaults.standard.object(forKey: Self.conversationKey) as? Bool ?? true } set { UserDefaults.standard.set(newValue, forKey: Self.conversationKey) } }

    @ObservationIgnored private weak var app: AppModel?
    @ObservationIgnored private let engine = AVAudioEngine()
    @ObservationIgnored private var request: SFSpeechAudioBufferRecognitionRequest?
    @ObservationIgnored private var task: SFSpeechRecognitionTask?
    @ObservationIgnored private var recognizer: SFSpeechRecognizer?
    @ObservationIgnored private var silenceTimer: Task<Void, Never>?
    @ObservationIgnored private var restartTimer: Task<Void, Never>?
    @ObservationIgnored private var command = ""
    @ObservationIgnored private var followUpDeadline: Date?
    /// Which `listen` call is current. Cancelling a recognition task makes it report an error later; without this check that
    /// stale error restarted listening, which cancelled the new task, and so on: an endless restart loop that kept the main
    /// thread busy starting the audio engine (measured: ~95% of main-thread samples, app-wide lag).
    @ObservationIgnored private var generation = 0
    @ObservationIgnored private var startedAt = Date.distantPast
    @ObservationIgnored private var quickFailures = 0

    func attach(_ app: AppModel) { self.app = app; if enabled && phase == .off { Task { await start() } } }

    func start() async {
        guard VoiceModel.canUseMic else { phase = .failed("This development build can't use the microphone. Use the packaged app."); return }
        let matcher = WakePhraseMatcher(phrase)
        guard matcher.isValid else { phase = .failed("Choose a wake phrase of at least one real word, for example “Hey Nova”."); return }
        let auth: SFSpeechRecognizerAuthorizationStatus = await withCheckedContinuation { c in SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0) } }
        guard auth == .authorized else { phase = .failed("Speech recognition is off for ArjunOS (System Settings → Privacy & Security → Speech Recognition)."); return }
        guard await AVCaptureDevice.requestAccess(for: .audio) else { phase = .failed("Microphone access is off for ArjunOS."); return }
        guard let rec = SFSpeechRecognizer(), rec.supportsOnDeviceRecognition else {
            phase = .failed("This Mac can't recognise speech on-device for your language, so the wake phrase stays off (nothing is sent to Apple)."); return
        }
        recognizer = rec
        enabled = true
        listen(.listening)
    }

    func stop() {
        enabled = false
        teardown()
        phase = .off
    }

    private func teardown() {
        silenceTimer?.cancel(); restartTimer?.cancel(); generation &+= 1     // late callbacks from the old task are ignored
        task?.cancel(); task = nil
        request?.endAudio(); request = nil
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
    }

    private func listen(_ p: Phase) {
        teardown()
        guard let rec = recognizer else { return }
        phase = p; heard = ""; command = ""
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.requiresOnDeviceRecognition = true
        req.shouldReportPartialResults = true
        request = req
        let input = engine.inputNode
        input.installTap(onBus: 0, bufferSize: 2048, format: input.outputFormat(forBus: 0)) { [weak req] buf, _ in req?.append(buf) }
        do { engine.prepare(); try engine.start() } catch { phase = .failed("The microphone couldn't start: \(error.localizedDescription)"); return }
        let matcher = WakePhraseMatcher(phrase)
        generation &+= 1
        let gen = generation
        startedAt = Date()
        task = rec.recognitionTask(with: req) { [weak self] result, error in
            Task { @MainActor in
                guard let self, self.generation == gen else { return }          // a cancelled, older task: ignore it
                if let result { self.handle(result.bestTranscription.formattedString, matcher: matcher) }
                if error != nil, self.enabled, self.phase == .listening { self.restartAfterError() }   // recognition ends now and then: start again
            }
        }
        restartTimer = Task { [weak self] in                                     // on-device tasks are limited to about a minute
            try? await Task.sleep(for: .seconds(50))
            if !Task.isCancelled, let self, self.enabled, self.phase == .listening { self.listen(.listening) }
        }
        if p == .command { armSilence(seconds: followUpDeadline == nil ? 4 : 8) }
    }

    /// Start listening again, backing off when recognition keeps failing right after it starts (1, 2, 4 … 30 s).
    private func restartAfterError() {
        quickFailures = Date().timeIntervalSince(startedAt) < 5 ? quickFailures + 1 : 0
        let delay = quickFailures == 0 ? 0 : min(30, pow(2, Double(quickFailures - 1)))
        restartTimer?.cancel()
        restartTimer = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(for: .seconds(delay)) }
            if !Task.isCancelled, let self, self.enabled, self.phase == .listening { self.listen(.listening) }
        }
    }

    private func handle(_ text: String, matcher: WakePhraseMatcher) {
        heard = text
        switch phase {
        case .listening:
            guard matcher.match(text) != nil else { return }
            NSSound(named: "Tink")?.play()
            command = matcher.remainder(text) ?? ""
            phase = .command; followUpDeadline = nil
            armSilence(seconds: command.isEmpty ? 4 : 1.4)
        case .command:
            let after = matcher.remainder(text) ?? text
            command = after
            armSilence(seconds: 1.4)
        default: break
        }
    }

    private func armSilence(seconds: Double) {
        silenceTimer?.cancel()
        silenceTimer = Task { [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            guard !Task.isCancelled, let self else { return }
            await self.finishCommand()
        }
    }

    private func finishCommand() async {
        let text = command.trimmingCharacters(in: .whitespacesAndNewlines)
        teardown()
        guard let app, !text.isEmpty, !HandsFreeRules.isStop(text) else {
            if HandsFreeRules.isStop(text) { NSSound(named: "Pop")?.play() }
            followUpDeadline = nil; if enabled { listen(.listening) }; return
        }
        phase = .thinking
        if app.selection != .chat { app.selection = .chat }
        app.send(text)
        while app.isStreaming { try? await Task.sleep(for: .milliseconds(200)) }
        if let last = app.current.messages.last, last.role == "assistant", !last.content.isEmpty {
            phase = .speaking
            await app.voice.speak(last.content)
            while app.voice.speaking { try? await Task.sleep(for: .milliseconds(200)) }    // never listen while speaking (it would hear itself)
        }
        guard enabled else { phase = .off; return }
        if conversation { followUpDeadline = Date().addingTimeInterval(20); listen(.command) } else { listen(.listening) }
    }
}

/// Settings → Wake phrase: opt-in, on-device only.
struct WakePhraseSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var phrase = HandsFree.shared.phrase
    @State private var test = ""
    var body: some View {
        let hf = HandsFree.shared
        SettingsPageScaffold(.wakePhrase) {
            SettingsGroup(footer: "Listening uses Apple's on-device speech recognition only: no audio or text leaves this Mac. While it is on, the microphone stays open and macOS shows the orange microphone dot.") {
                SettingToggleRow(title: "Listen for my wake phrase", subtitle: status(hf.phase),
                                 isOn: Binding(get: { hf.phase != .off && !isFailed(hf.phase) }, set: { v in if v { hf.phrase = phrase; Task { hf.attach(model); await hf.start() } } else { hf.stop() } }))
                SettingRow("Wake phrase", subtitle: "Any words you like. With a greeting such as “Hey”, the name alone will not wake it.") {
                    TextField("Hey Arjun", text: $phrase).glassField().frame(width: 220).onSubmit { hf.phrase = phrase }
                }
                SettingToggleRow(title: "Hands-free conversation", subtitle: "After each answer, keep listening for a follow-up without the wake phrase. Say “stop listening” to end.",
                                 isOn: Binding(get: { hf.conversation }, set: { hf.conversation = $0 }))
            }
            SettingsGroup("Try the phrase", footer: "Type what speech recognition might hear, to see if it would wake.") {
                SettingRow("Heard") { TextField("hey arjun what's on today", text: $test).glassField().frame(width: 260) }
                if !test.isEmpty {
                    let m = WakePhraseMatcher(phrase)
                    SettingStatus(text: m.match(test).map { "Wakes on “\($0)”" + (m.remainder(test).map { ", then asks: \($0)" } ?? "") } ?? "Would not wake.", kind: m.match(test) == nil ? .warning : .good)
                }
            }
            if !hf.heard.isEmpty { SettingStatus(text: "Last heard: \(hf.heard)", kind: .info) }
            SettingStatus(text: "Phone calls are not included: they need a paid telephony account.", kind: .info)
        }
        .onDisappear { hf.phrase = phrase }
    }
    private func isFailed(_ p: HandsFree.Phase) -> Bool { if case .failed = p { true } else { false } }
    private func status(_ p: HandsFree.Phase) -> String {
        switch p {
        case .off: "Off"; case .listening: "Listening for “\(HandsFree.shared.phrase)”"; case .command: "Listening to you…"
        case .thinking: "Thinking…"; case .speaking: "Speaking…"; case .failed(let m): m
        }
    }
}
