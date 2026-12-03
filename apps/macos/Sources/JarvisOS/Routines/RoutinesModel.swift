import SwiftUI
import UserNotifications
import JarvisCore

/// Routines as the app sees them, and the bridge → macOS notification hand-off.
/// The bridge decides when a routine fires and keeps the notification; the app shows it with UserNotifications and marks it delivered.
@MainActor @Observable
final class RoutinesModel {
    var list: RoutineList?
    var recent: [RoutineNotification] = []
    var error: String?
    var editing: RoutineDraftEditor?                 // the editor sheet
    var notificationsAllowed: Bool?                  // nil = not asked yet

    @ObservationIgnored private weak var app: AppModel?
    @ObservationIgnored private var notifierTask: Task<Void, Never>?

    struct RoutineDraftEditor: Identifiable { let id: String; var routineID: String?; var draft: RoutineDraft }

    func attach(_ app: AppModel) { self.app = app }

    /// Notifications only work in the packaged app (a bundle id is required); `swift run` builds skip them quietly.
    nonisolated static var canNotify: Bool { Bundle.main.bundleIdentifier != nil && Bundle.main.bundleURL.pathExtension == "app" }

    func refresh() async {
        guard let c = app?.bridge else { return }
        do {      // assign only what changed, so the page doesn't redraw every card on each poll
            let l = try await c.routines(), r = try await c.routineNotifications(limit: 20)
            if l != list { list = l }; if r != recent { recent = r }; if error != nil { error = nil }
        }
        catch { self.error = error.localizedDescription }
    }

    func save(_ e: RoutineDraftEditor) async {
        guard let c = app?.bridge else { return }
        do {
            if let id = e.routineID { _ = try await c.updateRoutine(id, e.draft) } else { _ = try await c.createRoutine(e.draft) }
            editing = nil; await refresh()
            if e.draft.kind == "morning" { morningCheck = (.distantPast, false); agendaPushed = .distantPast; await pushAgendaIfNeeded() }
            await requestPermissionIfNeeded()
        } catch { self.error = error.localizedDescription }
    }
    func delete(_ id: String) async { do { try await app?.bridge?.deleteRoutine(id); await refresh() } catch { self.error = error.localizedDescription } }
    func toggle(_ r: RoutineItem, _ on: Bool) async {
        var d = RoutineDraft(r); d.enabled = on
        do { _ = try await app?.bridge?.updateRoutine(r.id, d); await refresh() } catch { self.error = error.localizedDescription }
    }
    func runNow(_ id: String) async {
        if list?.routines.first(where: { $0.id == id })?.kind == "morning", let c = app?.bridge {   // fresh calendar and reminders first
            try? await c.putAgenda(await AgendaFeed.today()); agendaPushed = Date()
        }
        do { _ = try await app?.bridge?.runRoutine(id); await deliverPending(); await refresh() } catch { self.error = error.localizedDescription }
    }
    func setPaused(_ on: Bool) async { _ = try? await app?.bridge?.setRoutinesPaused(on); await refresh() }
    func clearHistory() async { try? await app?.bridge?.clearRoutineNotifications(); await refresh() }

    // MARK: notifications

    func requestPermissionIfNeeded() async {
        guard Self.canNotify, notificationsAllowed == nil else { return }
        notificationsAllowed = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])) ?? false
    }

    /// Polls the bridge for new notifications every 20 s while the app runs.
    func startNotifier() {
        guard notifierTask == nil else { return }
        notifierTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.deliverPending()
                await self?.pushAgendaIfNeeded()
                try? await Task.sleep(for: .seconds((self?.app?.windowIdle ?? false) ? 45 : 20))   // calmer while nobody is looking
            }
        }
    }

    // MARK: morning brief: today's calendar and reminders from the Calendar screen's EventKit store

    @ObservationIgnored private var agendaPushed: Date = .distantPast
    @ObservationIgnored private var morningCheck: (at: Date, wanted: Bool) = (.distantPast, false)

    /// Every 15 minutes, and only while an enabled morning brief exists, hands the bridge today's agenda (local reads, no prompts).
    func pushAgendaIfNeeded() async {
        guard let c = app?.bridge, Date().timeIntervalSince(agendaPushed) >= 15 * 60 else { return }
        if Date().timeIntervalSince(morningCheck.at) >= 15 * 60 {
            let l = (try? await c.routines()) ?? list
            morningCheck = (Date(), l?.routines.contains { $0.kind == "morning" && $0.enabled } ?? false)
        }
        guard morningCheck.wanted else { return }
        do { try await c.putAgenda(await AgendaFeed.today()); agendaPushed = Date() } catch {}
    }

    func deliverPending() async {
        guard let c = app?.bridge, let pending = try? await c.routineNotifications(undelivered: true, limit: 20), !pending.isEmpty else { return }
        for n in pending.reversed() {
            if Self.canNotify {
                let content = UNMutableNotificationContent()
                content.title = n.title
                content.body = String(n.body.prefix(400))          // the full brief is in Tasks → Routines
                content.sound = .default
                content.threadIdentifier = n.kind
                try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: n.id, content: content, trigger: nil))
            }
            try? await c.markNotificationDelivered(n.id)
        }
        if let r = try? await c.routineNotifications(limit: 20), r != recent { recent = r }
    }
}
