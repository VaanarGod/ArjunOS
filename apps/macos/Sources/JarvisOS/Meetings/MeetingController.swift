// SPDX-License-Identifier: AGPL-3.0-only
// Notice a call, ask, record it, hand it to the bridge when it ends. The "3 s on the mic, one card per call, end when the call app
// lets go of the mic" rules follow Atticus's checkMic (SaarthurR/atticus-mac, MIT); see CallDetector.swift.
import AppKit
import JarvisCore
import SwiftUI

@MainActor @Observable
final class MeetingController {
    enum Phase: Equatable {
        case idle
        case asking(app: String)
        case recording(app: String, id: String, since: Date)
        case saved(id: String, title: String)
        case failed(String)
    }

    static let watchKey = "meetingWatch"          // Work → Meetings → "Notice calls" (off until switched on)
    static let modelKey = "meetingModel"          // "endpoint|model" for the notes; "" = the chat's model when it is local
    /// How long the call app must be off the mic before the recording ends. Browser calls (Meet) release the mic while you're muted,
    /// so a short grace cut long meetings off at the first long mute. The silent tail is skipped when transcribing.
    static let callEndGrace: TimeInterval = 120

    private(set) var phase: Phase = .idle
    private(set) var othersCaptured = true
    var list: [Meeting] = []
    var error: String?

    @ObservationIgnored private weak var app: AppModel?
    @ObservationIgnored private let detector = CallDetector()
    @ObservationIgnored private var recorder: MeetingRecorder?
    @ObservationIgnored private var onMicSince: [String: Date] = [:]
    @ObservationIgnored private var askedThisCall = Set<String>()
    @ObservationIgnored private var callGoneAt: Date?
    @ObservationIgnored private var askTimeout: Task<Void, Never>?
    @ObservationIgnored private lazy var panel = MeetingPanel(controller: self)

    var watching: Bool { UserDefaults.standard.bool(forKey: Self.watchKey) }

    func attach(_ app: AppModel) {
        self.app = app
        detector.onTick = { [weak self] apps in self?.tick(apps) }
        if watching { detector.start() }
    }

    func setWatching(_ on: Bool) {
        UserDefaults.standard.set(on, forKey: Self.watchKey)
        if on { detector.start() } else if case .recording = phase { /* keep the running recording; stop() ends it */ } else { detector.stop(); dismiss() }
    }

    // MARK: detection
    private func tick(_ apps: Set<String>) {
        let now = Date()
        onMicSince = onMicSince.filter { apps.contains($0.key) }
        askedThisCall.formIntersection(apps)                      // a call that ends can be noticed again next time
        for a in apps where onMicSince[a] == nil { onMicSince[a] = now }
        switch phase {
        case .recording(let a, _, _) where a != "Meeting":       // a manual recording ("Meeting") only ends with Stop
            if apps.contains(a) { callGoneAt = nil }
            else if let gone = callGoneAt { if now.timeIntervalSince(gone) >= Self.callEndGrace { Task { await stop() } } }
            else { callGoneAt = now }                             // grace: muting in Meet/Teams can let go of the mic for a while
        case .asking(let a):
            if !apps.contains(a) { dismiss() }
        case .idle, .saved, .failed:
            guard watching, let a = onMicSince.first(where: { !askedThisCall.contains($0.key) && now.timeIntervalSince($0.value) >= 3 })?.key else { return }
            askedThisCall.insert(a); ask(a)
        default: break
        }
    }

    private func ask(_ app: String) {
        phase = .asking(app: app); panel.show()
        askTimeout?.cancel()
        askTimeout = Task { [weak self] in                        // ignored: the card goes away by itself
            try? await Task.sleep(nanoseconds: 45_000_000_000)
            guard !Task.isCancelled, let self, case .asking = self.phase else { return }
            self.dismiss()
        }
    }

    func dismiss() {
        askTimeout?.cancel()
        if case .recording = phase { return }
        phase = .idle; panel.hide()
    }

    // MARK: recording
    /// Starts recording `app`'s call (or, from the Meetings page, an in-person meeting named "Meeting").
    func start(app name: String) async {
        askTimeout?.cancel()
        guard let c = app?.bridge else { phase = .failed("ArjunOS's engine isn't running yet. Try again in a moment."); panel.show(); return }
        do {
            let m = try await c.startMeeting(app: name)
            guard let you = m.files?["you"], let others = m.files?["others"] else { throw RecorderError("The bridge didn't make a recording folder.") }
            let r = MeetingRecorder()
            r.onStreamError = { [weak self] msg in Task { @MainActor in self?.error = "The Mac's sound stopped recording: \(msg)" } }
            do { try await r.start(youURL: URL(fileURLWithPath: you), othersURL: URL(fileURLWithPath: others)) }
            catch { try? await c.deleteMeeting(m.id); throw error }
            recorder = r; othersCaptured = r.othersAvailable; callGoneAt = nil
            detector.keepTicking = name != "Meeting"              // keep watching the call app while we hold the mic too
            if name != "Meeting" { detector.start() }
            phase = .recording(app: name, id: m.id, since: Date()); panel.show()
            await refresh()
        } catch {
            phase = .failed(error.localizedDescription); panel.show(); hideSoon()
        }
    }

    func stop() async {
        guard case .recording(_, let id, _) = phase, let r = recorder else { return }
        recorder = nil; detector.keepTicking = false
        if !watching { detector.stop() }
        await r.stop()
        do {
            let m = try await app?.bridge?.finishMeeting(id, model: notesModel)
            phase = .saved(id: id, title: m?.title ?? "Meeting")
        } catch { phase = .failed("The recording was saved, but notes couldn't start: \(error.localizedDescription)") }
        panel.show(); hideSoon()
        await refresh()
    }

    private func hideSoon() {
        let p = phase
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 8_000_000_000)
            guard let self, self.phase == p else { return }
            self.phase = .idle; self.panel.hide()
        }
    }

    func openMeetings(select id: String? = nil) {
        selected = id
        app?.selection = .meetings
        NSApp.activate(ignoringOtherApps: true)
        NSApp.windows.first { $0.canBecomeMain && $0.isVisible }?.makeKeyAndOrderFront(nil)
        phase = .idle; panel.hide()
    }

    // MARK: the Meetings page
    var selected: String?

    var localModels: [ModelEntry] {
        (app?.chatModels ?? []).filter { $0.local != false && !$0.endpoint.hasPrefix("cloud:") && !$0.endpoint.hasPrefix("cli:") }
    }

    /// The model that writes the notes: the one picked on the Meetings page, else the chat's model when it is local, else the first local one.
    var notesModel: String {
        let keys = localModels.map(\.id)
        if let k = UserDefaults.standard.string(forKey: Self.modelKey), keys.contains(k) { return k }
        if let k = app?.selectedModelKey, keys.contains(k) { return k }
        return keys.first ?? ""
    }

    func refresh() async {
        guard let c = app?.bridge else { return }
        do { list = try await c.meetings(); error = nil } catch { self.error = error.localizedDescription }
    }

    func retry(_ id: String) async {
        guard let c = app?.bridge else { return }
        do { _ = try await c.retryMeeting(id, model: notesModel); await refresh() } catch { self.error = error.localizedDescription }
    }

    func delete(_ id: String) async {
        guard let c = app?.bridge else { return }
        do { try await c.deleteMeeting(id); if selected == id { selected = nil }; await refresh() } catch { self.error = error.localizedDescription }
    }

    func rename(_ id: String, _ title: String) async {
        guard let c = app?.bridge, !title.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        do { _ = try await c.renameMeeting(id, title: title); await refresh() } catch { self.error = error.localizedDescription }
    }

    func detail(_ id: String) async -> Meeting? { try? await app?.bridge?.meeting(id) }
}
