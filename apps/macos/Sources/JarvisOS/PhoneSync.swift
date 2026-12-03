// SPDX-License-Identifier: Apache-2.0
// The Mac app's side of what it shares with a paired iPhone: the chat list (the phone reads and writes the same JSON files
// through the bridge, see workspace/companion/chatsync.py) and the look (design + black tint). No new timers: the app looks
// again when it becomes active and on the bridge poll it already runs.
import AppKit
import JarvisCore

@MainActor
enum PhoneSync {
    static let appearanceUpdatedKey = "appearanceUpdated"
    private static var observer: NSObjectProtocol?
    private static var lastApplied: [String]?

    static func install(_ model: AppModel) {
        guard observer == nil else { return }
        observer = NotificationCenter.default.addObserver(forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { [weak model] _ in
            MainActor.assumeIsolated {
                model?.reloadChatsFromDisk()
                Task { await model?.syncAppearance() }
            }
        }
        Task { await model.syncAppearance() }
    }

    /// The look on this Mac right now, with the time it was last changed here.
    static func localAppearance() -> SharedAppearance {
        let d = UserDefaults.standard
        return SharedAppearance(design: d.string(forKey: UIDesign.storageKey) ?? UIDesign.classic.rawValue,
                                tint: d.string(forKey: DarkTint.storageKey) ?? DarkTint.black.rawValue,
                                updated: d.double(forKey: appearanceUpdatedKey))
    }

    /// Settings → Appearance changed here: remember when, and tell the bridge so paired phones follow.
    static func appearanceChanged(_ model: AppModel) {
        let now = localAppearance()
        if let l = lastApplied, l == [now.design, now.tint] { lastApplied = nil; return }     // the change came from the phone
        UserDefaults.standard.set(Date().timeIntervalSince1970, forKey: appearanceUpdatedKey)
        let a = localAppearance()
        Task { _ = try? await model.client?.setSharedAppearance(a) }
    }

    static func apply(_ a: SharedAppearance) {
        let d = UserDefaults.standard
        guard UIDesign(rawValue: a.design) != nil, let tint = DarkTint(rawValue: a.tint) else { return }
        lastApplied = [a.design, a.tint]
        DarkPalette.tint = tint                                       // the palette first, then the stored values redraw the windows
        if d.string(forKey: DarkTint.storageKey) != a.tint { d.set(a.tint, forKey: DarkTint.storageKey) }
        if d.string(forKey: UIDesign.storageKey) != a.design { d.set(a.design, forKey: UIDesign.storageKey) }
        d.set(a.updated, forKey: appearanceUpdatedKey)
    }
}

extension AppModel {
    /// Picks up chats the phone added, changed or deleted. Keeps chats that are only in memory (temporary, being written, or
    /// saved a moment ago and not on disk yet). Reloads the open chat if the phone changed it and nothing is streaming.
    func reloadChatsFromDisk() {
        guard let store else { return }
        Task { [weak self] in
            let list = await Task.detached(priority: .utility) { store.loadSummaries() }.value
            guard let self else { return }
            let onDisk = Set(list.map(\.id))
            let recent = Date().addingTimeInterval(-15)
            let keep = self.conversations.filter { c in
                !onDisk.contains(c.id) && (c.temporary || c.id == self.streamingConversationID || c.updatedAt > recent)
            }
            let merged = (list + keep).sorted { $0.updatedAt > $1.updatedAt }
            let sig: ([Conversation]) -> [String] = { $0.map { "\($0.id)|\(ChatSyncPlan.seconds($0.updatedAt))|\($0.title)" } }
            if sig(merged) != sig(self.conversations) { self.conversations = merged }
            if !self.isStreaming, let h = list.first(where: { $0.id == self.current.id }),
               ChatSyncPlan.seconds(h.updatedAt) > ChatSyncPlan.seconds(self.current.updatedAt) {
                let id = h.id
                if let full = await Task.detached(priority: .userInitiated, operation: { store.load(id) }).value,
                   !self.isStreaming, self.current.id == id { self.current = full }
            }
        }
    }

    /// The newer of this Mac's look and the one last set on a phone wins.
    func syncAppearance() async {
        guard let client else { return }
        let local = PhoneSync.localAppearance()
        let remote = try? await client.sharedAppearance()
        if let r = remote, r.updated > local.updated {
            if r.design != local.design || r.tint != local.tint || r.updated != local.updated { PhoneSync.apply(r) }
        } else if remote == nil || remote?.design != local.design || remote?.tint != local.tint {
            var a = local
            if a.updated == 0 { a.updated = Date().timeIntervalSince1970; UserDefaults.standard.set(a.updated, forKey: PhoneSync.appearanceUpdatedKey) }
            _ = try? await client.setSharedAppearance(a)
        }
    }
}
