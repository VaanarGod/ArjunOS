// SPDX-License-Identifier: Apache-2.0
import Foundation
import JarvisCore

/// Chat history and the look, shared with the Mac through its companion server (workspace/companion/chatsync.py).
/// Runs when the app connects, when you pull to refresh, after each answer and on delete; never in the background.
extension PhoneModel {
    private var knownKey: String { "chatSync.known" }
    private var deletedKey: String { "chatSync.deleted" }

    private var known: [UUID: Date] {
        get {
            let raw = UserDefaults.standard.dictionary(forKey: knownKey) as? [String: Double] ?? [:]
            return Dictionary(uniqueKeysWithValues: raw.compactMap { k, v in UUID(uuidString: k).map { ($0, Date(timeIntervalSince1970: v)) } })
        }
        set { UserDefaults.standard.set(Dictionary(uniqueKeysWithValues: newValue.map { ($0.key.uuidString, $0.value.timeIntervalSince1970) }), forKey: knownKey) }
    }
    var deletedHere: Set<UUID> {
        get { Set((UserDefaults.standard.stringArray(forKey: deletedKey) ?? []).compactMap(UUID.init(uuidString:))) }
        set { UserDefaults.standard.set(newValue.map(\.uuidString), forKey: deletedKey) }
    }

    /// Brings this phone's chats and the Mac's in line: the newer copy of each chat wins; deletions on either side follow.
    func syncChats() async {
        guard let c = client, link.isOnline, !syncingChats, let store else { return }
        syncingChats = true; defer { syncingChats = false }
        do {
            let plan = ChatSyncPlan.plan(local: localStamps(), remote: try await remoteStamps(c), known: known, deletedHere: deletedHere)
            for id in plan.deleteRemote { if (try? await c.deleteChat(id)) != nil { deletedHere.remove(id) } }
            for id in plan.download {
                guard let conv = try? await c.fetchChat(id) else { continue }
                if streaming && current.id == id { continue }                  // never swap a chat while its answer is being written
                try? store.save(conv)
                upsertHeader(conv)
                if current.id == id { current = conv }
            }
            for id in plan.upload {
                guard !(streaming && current.id == id), let conv = store.load(id) else { continue }
                _ = try? await c.uploadChat(conv)
            }
            for id in plan.deleteLocal where !(streaming && current.id == id) {
                try? store.delete(id); conversations.removeAll { $0.id == id }
                if current.id == id { newConversation() }
            }
            // what both sides now have, for spotting deletions next time
            let remote = try await remoteStamps(c)
            var k: [UUID: Date] = [:]
            for (id, l) in localStamps() where remote[id] != nil { k[id] = l }
            known = k
            lastChatSync = Date()
        } catch let e as CompanionError where e == .unauthorized { link = .unauthorized }
        catch { /* the next connect tries again */ }
    }

    /// One chat just changed here (an answer finished): send it to the Mac right away.
    func pushChat(_ conv: Conversation) {
        guard let c = client, link.isOnline, !conv.temporary else { return }
        Task { _ = try? await c.uploadChat(conv) }
    }

    /// Deleted here: delete on the Mac too (now, or at the next sync if the Mac can't be reached).
    func pushDelete(_ id: UUID) {
        deletedHere.insert(id)
        guard let c = client, link.isOnline else { return }
        Task { if (try? await c.deleteChat(id)) != nil { deletedHere.remove(id) } }
    }

    private func localStamps() -> [UUID: Date] {
        Dictionary(conversations.map { ($0.id, $0.updatedAt) }, uniquingKeysWith: { max($0, $1) })
    }
    private func remoteStamps(_ c: CompanionClient) async throws -> [UUID: Date] {
        var out: [UUID: Date] = [:]
        for h in try await c.chatList() { if let id = UUID(uuidString: h.id), let d = ChatSyncPlan.date(h.updatedAt) { out[id] = d } }
        return out
    }
    private func upsertHeader(_ conv: Conversation) {
        var h = conv; h.messages = []
        conversations.removeAll { $0.id == conv.id }
        conversations.append(h)
        conversations.sort { $0.updatedAt > $1.updatedAt }
    }

    // MARK: appearance

    /// The newer of the Mac's look and this phone's wins (only while "Same look as my Mac" is on).
    func syncAppearance() async {
        let look = PhoneLook.shared
        guard look.followMac, let c = client, link.isOnline, let remote = try? await c.appearance() else {
            if PhoneLook.shared.followMac, let c = client, link.isOnline, PhoneLook.shared.updated > 0 { _ = try? await c.setAppearance(PhoneLook.shared.shared) }
            return
        }
        if remote.updated > look.updated { look.apply(remote) }
        else if look.updated > remote.updated { _ = try? await c.setAppearance(look.shared) }
    }

    func pushAppearance() {
        guard PhoneLook.shared.followMac else { return }
        Task { await syncAppearance() }
    }
}
