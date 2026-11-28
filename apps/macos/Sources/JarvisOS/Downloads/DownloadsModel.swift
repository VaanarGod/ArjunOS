import SwiftUI
import JarvisCore

/// The app side of the shared download manager: asks for consent, shows progress, and lets the user cancel, retry or delete.
/// The bridge does the downloading (pinned sources, checksums, resume) and refuses anything without consent or in offline mode.
@MainActor @Observable
final class DownloadsModel {
    var overview: DownloadsOverview?
    var consentItem: DownloadItem?                 // shown in the consent sheet; nothing starts until the user clicks Download
    var error: String?

    @ObservationIgnored private weak var app: AppModel?
    @ObservationIgnored private var pollTask: Task<Void, Never>?
    @ObservationIgnored private var whenDone: [String: () async -> Void] = [:]
    @ObservationIgnored private var whenDeclined: [String: () -> Void] = [:]

    func attach(_ app: AppModel) { self.app = app }

    var items: [DownloadItem] { overview?.items ?? [] }
    func item(_ id: String) -> DownloadItem? { items.first { $0.id == id } }
    var anyActive: Bool { items.contains { $0.job?.active == true } }

    func refresh() async {
        guard let c = app?.bridge else { return }
        do {
            let old = overview
            overview = try await c.downloads()
            for it in items where it.job?.state == "done" && old?.items.first(where: { $0.id == it.id })?.job?.state != "done" {
                if let then = whenDone.removeValue(forKey: it.id) { await then() }
            }
        } catch { self.error = error.localizedDescription }
    }

    /// Shows the consent sheet for one item. `then` runs once the download has finished (for example: switch the feature on).
    func offer(_ id: String, then: (() async -> Void)? = nil, declined: (() -> Void)? = nil) async {
        await refresh()
        guard let it = item(id) else { error = "That download isn't available in this version."; return }
        if let then { whenDone[id] = then }
        if let declined { whenDeclined[id] = declined }
        if it.installed { if let t = whenDone.removeValue(forKey: id) { await t() }; return }
        consentItem = it
    }

    /// The user clicked Download in the consent sheet.
    func confirm(_ it: DownloadItem) async {
        consentItem = nil; whenDeclined[it.id] = nil
        guard let c = app?.bridge else { return }
        error = nil
        do { _ = try await c.startDownload(it.id); await refresh(); startPolling() }
        catch { self.error = error.localizedDescription }
    }

    func decline() {
        if let id = consentItem?.id { whenDone[id] = nil; whenDeclined.removeValue(forKey: id)?() }
        consentItem = nil
    }

    func cancel(_ id: String) async { _ = try? await app?.bridge?.cancelDownload(id); await refresh() }

    func delete(_ id: String) async {
        guard let c = app?.bridge else { return }
        do { try await c.deleteDownload(id); await refresh() } catch { self.error = error.localizedDescription }
    }

    func startPolling() {
        guard pollTask == nil else { return }
        pollTask = Task { [weak self] in
            while let self, !Task.isCancelled {
                await self.refresh()
                if !self.anyActive { break }
                try? await Task.sleep(for: .milliseconds(700))
            }
            self?.pollTask = nil
        }
    }
}
