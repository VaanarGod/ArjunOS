import Foundation
import JarvisCore

/// The optional Voice step of setup: the person ticks speech input and/or spoken replies, and the bridge's own download manager
/// fetches the pieces (SHA-256 checked, partial files resumed with HTTP Range). Nothing is downloaded unless ticked and confirmed.
/// Without them, push-to-talk and spoken replies use Apple's built-in speech, so skipping is always fine.
extension SetupWizardModel {
    static let voiceRuntime = "tool.sherpa-onnx"
    static let voiceInputItem = "stt.whisper-base.en"
    static let voiceOutputItem = "tts.kokoro-multi-lang-v1_0"

    /// Catalog ids the current choices need.
    var voiceNeeded: [String] {
        var ids: [String] = []
        if voiceInput || voiceOutput { ids.append(Self.voiceRuntime) }
        if voiceInput { ids.append(Self.voiceInputItem) }
        if voiceOutput { ids.append(Self.voiceOutputItem) }
        return ids
    }
    private var neededItems: [DownloadItem] { voiceItems.filter { voiceNeeded.contains($0.id) } }
    /// Bytes still to download for the current choices.
    var voiceBytesToGet: Int64 { neededItems.filter { !$0.installed }.reduce(0) { $0 + Int64($1.size) } }
    var voiceProgress: (done: Int64, total: Int64) {
        let items = neededItems.filter { !$0.installed || $0.job != nil }
        let total = items.reduce(Int64(0)) { $0 + Int64($1.job?.totalBytes ?? $1.size) }
        let done = items.reduce(Int64(0)) { $0 + ($1.installed ? Int64($1.size) : Int64($1.job?.doneBytes ?? 0)) }
        return (done, total)
    }
    var voiceBusy: Bool { voicePhase == .loading || voicePhase == .downloading }

    func item(_ id: String) -> DownloadItem? { voiceItems.first { $0.id == id } }

    /// Reads sizes and what is already installed (the page shows them before anything is downloaded).
    func loadVoiceItems() {
        guard !voiceBusy else { return }
        voiceTask = Task { [weak self] in
            guard let self else { return }
            guard let c = self.app?.client else { self.voicePhase = .failed("The bridge is not running. Go back to the Python step."); return }
            self.voicePhase = .loading
            do {
                let all = try await c.downloads()
                self.voiceItems = all.items.filter { [Self.voiceRuntime, Self.voiceInputItem, Self.voiceOutputItem].contains($0.id) }
                if all.offline { self.voicePhase = .failed("Offline mode is on (Settings → General), so nothing can be downloaded. Skip this step or turn offline mode off."); return }
                let allThere = !self.voiceNeeded.isEmpty && self.neededItems.allSatisfy(\.installed)
                self.voicePhase = allThere ? .ready : (self.state.status(.voice) == .skipped ? .skipped : .idle)
                if allThere { self.mark(.voice, .done) }
            } catch { self.voicePhase = .failed(SetupSupport.describe(error)) }
        }
    }

    /// Downloads what the ticked choices need (only after the person pressed Download). Polls once a second while it runs.
    func downloadVoice() {
        guard !voiceBusy, let c = app?.client else { return }
        let ids = voiceNeeded
        guard !ids.isEmpty else { return skipVoice() }
        if let p = SetupSupport.spaceProblem(needed: voiceBytesToGet * 2, free: SetupSupport.freeBytes(at: supportDir)) {
            voicePhase = .failed(p); mark(.voice, .failed, p); return
        }
        voicePhase = .downloading; mark(.voice, .running)
        say("Downloading voice: \(ids.compactMap { self.item($0)?.title }.joined(separator: ", ")) (\(SetupSupport.gb(voiceBytesToGet))).")
        voiceTask = Task { [weak self] in
            guard let self else { return }
            do {
                for id in ids where !(self.item(id)?.installed ?? false) && !(self.item(id)?.job?.active ?? false) { try await c.startDownload(id) }
                var failures = 0
                while !Task.isCancelled {
                    try await Task.sleep(nanoseconds: 1_000_000_000)
                    guard let all = try? await c.downloads() else { failures += 1; if failures > 20 { throw BridgeSetup.SetupError("Lost contact with the bridge.") }; continue }
                    failures = 0
                    self.voiceItems = all.items.filter { [Self.voiceRuntime, Self.voiceInputItem, Self.voiceOutputItem].contains($0.id) }
                    let need = self.neededItems
                    if let bad = need.first(where: { $0.job?.state == "failed" }) {
                        throw BridgeSetup.SetupError("\(bad.title): \(bad.job?.error ?? "the download failed"). Press Retry to continue where it stopped.")
                    }
                    if need.allSatisfy(\.installed) { break }
                    if need.contains(where: { $0.job?.state == "cancelled" }) && !need.contains(where: { $0.job?.active ?? false }) {
                        self.voicePhase = .paused; self.mark(.voice, .paused, "Paused."); return
                    }
                }
                guard !Task.isCancelled else { return }
                self.voicePhase = .ready; self.mark(.voice, .done)
                self.say("Voice is ready.")
            } catch {
                guard !Task.isCancelled else { return }
                let m = SetupSupport.describe(error); self.say(m); self.voicePhase = .failed(m); self.mark(.voice, .failed, m)
            }
        }
    }

    func voiceChoiceChanged() {
        guard !voiceBusy, voicePhase != .paused else { return }
        if !voiceNeeded.isEmpty && neededItems.count == voiceNeeded.count && neededItems.allSatisfy(\.installed) { voicePhase = .ready; mark(.voice, .done) }
        else if voicePhase == .ready || voicePhase == .skipped { voicePhase = .idle; mark(.voice, .pending) }
    }

    /// Stops the running downloads; the bridge keeps the partial files and resumes them on Download.
    func pauseVoice() {
        voiceTask?.cancel()
        voicePhase = .paused; mark(.voice, .paused, "Paused by you.")
        guard let c = app?.client else { return }
        let active = neededItems.filter { $0.job?.active ?? false }.map(\.id)
        Task { for id in active { _ = try? await c.cancelDownload(id) } }
    }

    func skipVoice() {
        if voicePhase == .downloading { pauseVoice() }
        voicePhase = .skipped; mark(.voice, .skipped, "Skipped; Apple's built-in speech is used.")
        say("Skipped voice downloads. Push-to-talk and spoken replies use Apple's built-in speech; add voices later in Settings → Voice.")
    }

    /// For the final check: what the person chose, and whether it is really installed.
    func voiceCheck() async -> (Check.State, String) {
        if state.status(.voice) == .skipped || voiceNeeded.isEmpty { return (.warn, "Not downloaded (you chose not to). Apple's built-in speech is used.") }
        guard let c = app?.client, let all = try? await c.downloads() else { return (.warn, "Could not ask the bridge.") }
        let need = all.items.filter { voiceNeeded.contains($0.id) }
        let missing = need.filter { !$0.installed }.map(\.title)
        return missing.isEmpty ? (.ok, need.filter { $0.id != Self.voiceRuntime }.map(\.title).joined(separator: ", ") + " installed")
                               : (.warn, "Not downloaded yet: \(missing.joined(separator: ", ")). Apple's built-in speech is used until then.")
    }
}
