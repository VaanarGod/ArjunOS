// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import Security
import JarvisCore

/// App state: the pairing (token in the iPhone Keychain), the chosen model, and the conversations (JSON files on the phone,
/// the same format the Mac app uses). Only the Mac's companion server is ever contacted.
@MainActor @Observable
final class PhoneModel {
    var pairing: CompanionPairingInfo?
    var macName: String?
    var models: [CompanionModel] = []
    var modelRef: String? { didSet { UserDefaults.standard.set(modelRef, forKey: "modelRef") } }
    var conversations: [Conversation] = []
    var current = Conversation()
    var streaming = false
    var error: String?

    private let store: ConversationStore?
    private var streamTask: Task<Void, Never>?

    init() {
        let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("conversations")
        store = try? ConversationStore(directory: dir)
        pairing = Keychain.load()
        modelRef = UserDefaults.standard.string(forKey: "modelRef")
        conversations = store?.loadSummaries() ?? []
    }

    var client: CompanionClient? { pairing.map { CompanionClient(pairing: $0) } }

    // MARK: pairing
    func pair(with code: String) async -> Bool {
        guard let p = CompanionPairingInfo.parse(code) else {
            error = "That isn't an ArjunOS pairing code. On the Mac: Settings → Remote access → Pair a phone."; return false
        }
        do {
            let ping = try await CompanionClient(pairing: p).ping()
            Keychain.save(p); pairing = p; macName = ping.device; error = nil
            await refreshModels(); return true
        } catch { self.error = error.localizedDescription; return false }
    }

    func unpair() { Keychain.clear(); pairing = nil; models = []; macName = nil }

    func connect() async {
        guard let c = client else { return }
        do { macName = try await c.ping().device; error = nil; await refreshModels() } catch { self.error = error.localizedDescription }
    }

    func refreshModels() async {
        guard let c = client else { return }
        do {
            models = try await c.models()
            if modelRef == nil || !models.contains(where: { $0.ref == modelRef }) { modelRef = models.first(where: \.local)?.ref ?? models.first?.ref }
        } catch { self.error = error.localizedDescription }
    }

    // MARK: conversations
    func newConversation() { stop(); current = Conversation(title: "New chat") }

    func open(_ c: Conversation) { stop(); current = store?.load(c.id) ?? c }

    func delete(_ c: Conversation) {
        try? store?.delete(c.id); conversations.removeAll { $0.id == c.id }
        if current.id == c.id { newConversation() }
    }

    func send(_ text: String) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !streaming, let c = client else { if client == nil { error = CompanionError.notPaired.localizedDescription }; return }
        guard let model = modelRef else { error = "Pick a model first."; return }
        current.messages.append(ChatMessage(role: "user", content: t))
        if current.messages.count == 1 { current.title = String(t.prefix(48)) }
        current.messages.append(ChatMessage(role: "assistant", content: "", model: model))
        streaming = true; error = nil
        let history = Array(current.messages.dropLast())
        streamTask = Task {
            do {
                for try await ev in c.chat(model: model, messages: history) {
                    switch ev {
                    case .delta(let d): current.messages[current.messages.count - 1].content += d
                    case .error(let e): error = e
                    case .done: break
                    }
                }
            } catch { self.error = error.localizedDescription }
            streaming = false
            if current.messages.last?.content.isEmpty == true { current.messages.removeLast() }
            save()
        }
    }

    func stop() { streamTask?.cancel(); streamTask = nil; streaming = false }

    private func save() {
        current.updatedAt = Date()
        try? store?.save(current)
        conversations.removeAll { $0.id == current.id }
        var header = current; header.messages = []
        conversations.insert(header, at: 0)
    }
}

/// The pairing token lives in the iPhone Keychain, readable only after the phone is first unlocked.
enum Keychain {
    static let account = "arjunos.pairing"
    static func save(_ p: CompanionPairingInfo) {
        guard let data = try? JSONEncoder().encode(p) else { return }
        clear()
        SecItemAdd([kSecClass: kSecClassGenericPassword, kSecAttrAccount: account, kSecValueData: data,
                    kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly] as CFDictionary, nil)
    }
    static func load() -> CompanionPairingInfo? {
        var out: AnyObject?
        guard SecItemCopyMatching([kSecClass: kSecClassGenericPassword, kSecAttrAccount: account, kSecReturnData: true] as CFDictionary, &out) == errSecSuccess,
              let d = out as? Data else { return nil }
        return try? JSONDecoder().decode(CompanionPairingInfo.self, from: d)
    }
    static func clear() { SecItemDelete([kSecClass: kSecClassGenericPassword, kSecAttrAccount: account] as CFDictionary) }
}
