// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import Security
import JarvisCore

/// App state: the pairing (token in the iPhone Keychain), the connection to the Mac, the chosen model and agent, the Mac's
/// dashboard (status, services, activity) and the conversations (JSON files on the phone, the same format the Mac app uses).
/// Only the Mac's companion server is ever contacted.
@MainActor @Observable
final class PhoneModel {
    enum Link: Equatable {
        case idle, connecting, online, offline(String), unauthorized
        var title: String {
            switch self {
            case .idle: "Not connected"; case .connecting: "Connecting…"; case .online: "Connected"
            case .offline: "Can't reach your Mac"; case .unauthorized: "Pair again"
            }
        }
        var isOnline: Bool { self == .online }
    }

    var pairing: CompanionPairingInfo?
    var macName: String?
    var link: Link = .idle
    var lastSeen: Date?
    var retryIn: Int?
    var models: [CompanionModel] = []
    var modelRef: String? { didSet { UserDefaults.standard.set(modelRef, forKey: "modelRef") } }
    var agentID: String? { didSet { UserDefaults.standard.set(agentID, forKey: "agentID") } }
    var status: CompanionStatusInfo?
    var agents: [CompanionAgent] = []
    var activity: CompanionActivity?
    var voiceStatus: CompanionVoiceStatus?
    var conversations: [Conversation] = []
    var current = Conversation()
    var streaming = false
    var error: String?
    /// Called with each finished assistant reply (the voice screen speaks it).
    var onReply: ((String) -> Void)?
    var onDelta: ((String) -> Void)?
    var pendingPhotos: [Attachment] = []               // photos to send with the next message (voice mode: "what is this?")                   // the reply so far, while it streams (voice mode speaks finished sentences early)

    let network = NetworkWatch()
    private let store: ConversationStore?
    private var streamTask: Task<Void, Never>?
    private var retryTask: Task<Void, Never>?
    private var failures = 0

    init() {
        let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("conversations")
        store = try? ConversationStore(directory: dir)
        pairing = Keychain.load()
        modelRef = UserDefaults.standard.string(forKey: "modelRef")
        agentID = UserDefaults.standard.string(forKey: "agentID")
        conversations = store?.loadSummaries() ?? []
        network.onChange = { [weak self] in Task { await self?.networkChanged() } }
    }

    var client: CompanionClient? { pairing.map { CompanionClient(pairing: $0) } }
    var activeModel: CompanionModel? { models.first { $0.ref == modelRef } }
    var activeAgent: CompanionAgent? { agents.first { $0.id == agentID } }
    var pairedOverTailscale: Bool { pairing.map { Self.isTailscaleHost($0.host) } ?? false }

    static func isTailscaleHost(_ h: String) -> Bool {
        let host = h.lowercased()
        if host.hasSuffix(".ts.net") || host.hasPrefix("fd7a:115c:a1e0:") { return true }
        let p = host.split(separator: ".").compactMap { Int($0) }
        return p.count == 4 && p[0] == 100 && (64...127).contains(p[1])
    }

    // MARK: pairing
    func pair(with code: String) async -> Bool {
        guard let p = CompanionPairingInfo.parse(code) else {
            error = "That isn't an ArjunOS pairing code. On the Mac: Settings → Remote access → Pair a device."; return false
        }
        do {
            let ping = try await CompanionClient(pairing: p).ping()
            Keychain.save(p); pairing = p; macName = ping.device; error = nil
            await connect(); return true
        } catch { self.error = error.localizedDescription; return false }
    }

    func unpair() {
        Keychain.clear(); pairing = nil; models = []; macName = nil; status = nil; agents = []; activity = nil
        retryTask?.cancel(); link = .idle
    }

    // MARK: connection (reconnects with a growing pause while the app is open; nothing runs in the background)
    func connect() async {
        guard let c = client else { link = .idle; return }
        retryTask?.cancel(); retryTask = nil; retryIn = nil
        if link != .online { link = .connecting }
        do {
            macName = try await c.ping().device
            link = .online; lastSeen = Date(); failures = 0; error = nil
            await refreshAll()
        } catch let e as CompanionError where e == .unauthorized {
            link = .unauthorized; error = e.localizedDescription
        } catch {
            link = .offline(error.localizedDescription); failures += 1
            scheduleRetry()
        }
    }

    private func scheduleRetry() {
        let wait = min(30, 2 << min(failures, 4))                 // 4, 8, 16, 30, 30 s
        retryTask?.cancel()
        retryTask = Task { [weak self] in
            for left in stride(from: wait, to: 0, by: -1) {
                if Task.isCancelled { return }
                self?.retryIn = left
                try? await Task.sleep(for: .seconds(1))
            }
            if Task.isCancelled { return }
            self?.retryIn = nil
            await self?.connect()
        }
    }

    /// The app went to the background: stop retrying (iOS would suspend us anyway).
    func pause() { retryTask?.cancel(); retryTask = nil; retryIn = nil }

    private func networkChanged() async {
        guard pairing != nil else { return }
        if !link.isOnline || network.changedInterface { await connect() }
    }

    func refreshAll() async {
        guard let c = client else { return }
        async let m: Void = refreshModels()
        async let s = try? c.status()
        async let v = try? c.voiceStatus()
        let (st, vs) = await (s, v)
        _ = await m
        if let st { status = st; lastSeen = Date() }
        if let vs { voiceStatus = vs }
        await refreshActivity()
    }

    func refreshActivity() async {
        guard let c = client else { return }
        if status?.shareActivity == true {
            agents = (try? await c.agents().agents) ?? agents
            activity = try? await c.activity()
        } else { agents = []; activity = nil }
        if let a = agentID, !agents.contains(where: { $0.id == a }) { agentID = nil }
    }

    func refreshModels() async {
        guard let c = client else { return }
        do {
            models = try await c.models()
            if modelRef == nil || !models.contains(where: { $0.ref == modelRef }) { modelRef = models.first(where: \.local)?.ref ?? models.first?.ref }
        } catch let e as CompanionError where e == .unauthorized { link = .unauthorized; error = e.localizedDescription }
        catch { self.error = error.localizedDescription }
    }

    // MARK: conversations
    func newConversation() { stop(); current = Conversation(title: "New chat") }

    func open(_ c: Conversation) { stop(); current = store?.load(c.id) ?? c }

    func delete(_ c: Conversation) {
        try? store?.delete(c.id); conversations.removeAll { $0.id == c.id }
        if current.id == c.id { newConversation() }
    }

    func send(_ text: String, voice: Bool = false) {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !streaming, let c = client else { if client == nil { error = CompanionError.notPaired.localizedDescription }; return }
        guard let model = modelRef else { error = "Pick a model first."; return }
        var asked = ChatMessage(role: "user", content: t)
        if !pendingPhotos.isEmpty { asked.attachments = pendingPhotos; pendingPhotos = [] }
        current.messages.append(asked)
        if current.messages.count == 1 { current.title = String(t.prefix(48)) }
        current.messages.append(ChatMessage(role: "assistant", content: "", model: model))
        streaming = true; error = nil
        let history = Array(current.messages.dropLast())
        let agent = activeAgent?.id
        streamTask = Task {
            do {
                for try await ev in c.chat(model: model, messages: history, agent: agent, voice: voice) {
                    switch ev {
                    case .delta(let d): current.messages[current.messages.count - 1].content += d; onDelta?(current.messages[current.messages.count - 1].content)
                    case .error(let e): error = e
                    case .done: break
                    }
                }
                link = .online; lastSeen = Date()
            } catch let e as CompanionError {
                self.error = e.localizedDescription
                if case .unreachable(let m) = e { link = .offline(m); scheduleRetry() }
                if e == .unauthorized { link = .unauthorized }
            } catch { self.error = error.localizedDescription }
            streaming = false
            if current.messages.last?.content.isEmpty == true { current.messages.removeLast() }
            else if !Task.isCancelled, let reply = current.messages.last?.content { onReply?(reply) }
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
