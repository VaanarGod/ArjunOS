// SPDX-License-Identifier: AGPL-3.0-only
// Workspace features ported from Odysseus (github.com/odysseus-dev/odysseus, AGPL-3.0). See NOTICE.
import Foundation

/// API calls for the Odysseus workspace features. Kept in their own file so they never collide with other features' calls.
extension BridgeClient {
    // MARK: Cloud models (off until the user adds a key; blocked in offline mode)
    public func cloudStatus() async throws -> CloudStatus { try await get("/v1/cloud") }
    struct CloudConnectBody: Encodable { var apiKey: String; var baseUrl: String?; var label: String? }
    public func connectCloud(_ id: String, apiKey: String, baseURL: String? = nil, label: String? = nil) async throws -> CloudConnectResult {
        try await send("PUT", "/v1/cloud/providers/\(Self.pathSafe(id))", body: CloudConnectBody(apiKey: apiKey, baseUrl: baseURL, label: label))
    }
    struct CloudEnableBody: Encodable { var enabled: Bool }
    struct CloudEnableResult: Decodable { var id: String; var enabled: Bool }
    public func setCloudEnabled(_ id: String, _ on: Bool) async throws {
        let _: CloudEnableResult = try await send("PATCH", "/v1/cloud/providers/\(Self.pathSafe(id))", body: CloudEnableBody(enabled: on))
    }
    struct CloudRemoved: Decodable { var removed: String }
    public func disconnectCloud(_ id: String) async throws { let _: CloudRemoved = try await send("DELETE", "/v1/cloud/providers/\(Self.pathSafe(id))") }
    public func testCloud(_ id: String) async throws -> CloudTest { try await send("POST", "/v1/cloud/providers/\(Self.pathSafe(id))/test") }
    struct CloudPrivacyBody: Codable { var sharePersonalContext: Bool }
    public func setCloudSharesPersonalContext(_ on: Bool) async throws {
        let _: CloudPrivacyBody = try await send("PUT", "/v1/cloud/privacy", body: CloudPrivacyBody(sharePersonalContext: on))
    }
}

extension BridgeClient {
    // MARK: Automatic memory and skills
    public func learningStatus() async throws -> LearningStatus { try await get("/v1/learning") }
    public struct LearningPatch: Encodable, Sendable {
        public var autoMemory: Bool?; public var autoSkills: Bool?; public var skillReview: Bool?; public var useSkills: Bool?
        public init(autoMemory: Bool? = nil, autoSkills: Bool? = nil, skillReview: Bool? = nil, useSkills: Bool? = nil) {
            self.autoMemory = autoMemory; self.autoSkills = autoSkills; self.skillReview = skillReview; self.useSkills = useSkills
        }
    }
    @discardableResult public func updateLearning(_ p: LearningPatch) async throws -> LearningStatus { try await send("PUT", "/v1/learning", body: p) }
    public func skills() async throws -> [SkillRecord] { (try await get("/v1/skills", as: SkillList.self)).skills }
    public func skill(_ name: String) async throws -> SkillDetail { try await get("/v1/skills/\(Self.pathSafe(name))") }
    struct SkillNewBody: Encodable { var title: String; var whenToUse: String; var steps: [String]; var tags: [String] }
    @discardableResult public func addSkill(title: String, whenToUse: String, steps: [String], tags: [String]) async throws -> SkillRecord {
        try await send("POST", "/v1/skills", body: SkillNewBody(title: title, whenToUse: whenToUse, steps: steps, tags: tags))
    }
    struct SkillTextBody: Encodable { var markdown: String }
    @discardableResult public func saveSkill(_ name: String, markdown: String) async throws -> SkillRecord {
        try await send("PUT", "/v1/skills/\(Self.pathSafe(name))", body: SkillTextBody(markdown: markdown))
    }
    struct SkillStatusBody: Encodable { var status: String }
    @discardableResult public func setSkillStatus(_ name: String, _ status: String) async throws -> SkillRecord {
        try await send("PATCH", "/v1/skills/\(Self.pathSafe(name))", body: SkillStatusBody(status: status))
    }
    struct SkillDeleted: Decodable { var deleted: String }
    public func deleteSkill(_ name: String) async throws { let _: SkillDeleted = try await send("DELETE", "/v1/skills/\(Self.pathSafe(name))") }
}

extension BridgeClient {
    /// POSTs a JSON body and streams the bridge's server-sent events, decoded as E. Cancelling the consumer cancels the request.
    func workspaceStream<B: Encodable, E: Decodable & Sendable>(_ path: String, body: B, as: E.Type) throws -> AsyncThrowingStream<E, Error> {
        let req = makeRequest(path, method: "POST", body: try encoder.encode(body), timeout: 900)
        let session = self.session, decoder = self.decoder
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, resp) = try await session.bytes(for: req)
                    guard let http = resp as? HTTPURLResponse else { throw BridgeError.transport("non-HTTP response") }
                    guard (200..<300).contains(http.statusCode) else {
                        var raw = ""
                        for try await line in bytes.lines { raw += line }
                        let msg = (try? JSONSerialization.jsonObject(with: Data(raw.utf8)) as? [String: Any])
                            .flatMap { ($0["detail"] ?? $0["error"]) as? String } ?? "request failed"
                        throw BridgeError.http(status: http.statusCode, message: msg)
                    }
                    for try await line in bytes.lines {
                        guard let payload = SSE.dataPayload(line), let data = payload.data(using: .utf8) else { continue }
                        do { continuation.yield(try decoder.decode(E.self, from: data)) }
                        catch { throw BridgeError.decoding(String(describing: error)) }
                    }
                    continuation.finish()
                } catch is CancellationError { continuation.finish() }
                catch { continuation.finish(throwing: error) }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    // MARK: Personas
    public func personas() async throws -> PersonaList { try await get("/v1/personas") }
    struct ActiveBody: Encodable { var id: String? 
        func encode(to e: Encoder) throws { var c = e.container(keyedBy: K.self); try c.encode(id, forKey: .id) }   // send null explicitly
        enum K: String, CodingKey { case id }
    }
    struct ActiveResult: Decodable { var active: String? }
    public func setActivePersona(_ id: String?) async throws { let _: ActiveResult = try await send("PUT", "/v1/personas/active", body: ActiveBody(id: id)) }
    public struct PersonaBody: Encodable, Sendable {
        public var id: String?; public var name: String; public var systemPrompt: String; public var temperature: Double; public var maxTokens: Int
        public var personaMemorySchema: String
        public init(id: String?, name: String, systemPrompt: String, temperature: Double, maxTokens: Int, personaMemorySchema: String = "general") {
            self.id = id; self.name = name; self.systemPrompt = systemPrompt; self.temperature = temperature; self.maxTokens = maxTokens
            self.personaMemorySchema = personaMemorySchema
        }
    }
    @discardableResult public func savePersona(_ p: PersonaBody) async throws -> PersonaRecord { try await send("POST", "/v1/personas", body: p) }
    struct PDeleted: Decodable { var deleted: String }
    public func deletePersona(_ id: String) async throws { let _: PDeleted = try await send("DELETE", "/v1/personas/\(Self.pathSafe(id))") }
    struct PCleared: Decodable { var cleared: String }
    public func clearPersonaMemory(_ id: String) async throws { let _: PCleared = try await send("DELETE", "/v1/personas/\(Self.pathSafe(id))/memory") }
    struct ExpandBody: Encodable { var model: String; var name: String; var notes: String }
    struct ExpandResult: Decodable { var prompt: String }
    public func expandPersona(model: String, name: String, notes: String) async throws -> String {
        (try await send("POST", "/v1/personas/expand", body: ExpandBody(model: model, name: name, notes: notes), as: ExpandResult.self)).prompt
    }
    struct GroupsBody: Codable { var groups: [GroupPreset] }
    public func saveGroupPresets(_ groups: [GroupPreset]) async throws { let _: GroupsBody = try await send("PUT", "/v1/personas/groups", body: GroupsBody(groups: groups)) }

    // MARK: Group chat / debate
    struct GroupBody: Encodable { var participants: [GroupParticipant]; var transcript: [GroupTurn]; var mode: String; var rounds: Int; var conclude: Bool }
    public func groupStream(participants: [GroupParticipant], transcript: [GroupTurn], mode: String, rounds: Int, conclude: Bool) throws -> AsyncThrowingStream<GroupEvent, Error> {
        try workspaceStream("/v1/group", body: GroupBody(participants: participants, transcript: transcript, mode: mode, rounds: rounds, conclude: conclude), as: GroupEvent.self)
    }

    // MARK: Compare
    struct CompareBody: Encodable { var prompt: String; var models: [String]; var blind: Bool; var parallel: Bool }
    public func compareStream(prompt: String, models: [String], blind: Bool, parallel: Bool) throws -> AsyncThrowingStream<CompareEvent, Error> {
        try workspaceStream("/v1/compare", body: CompareBody(prompt: prompt, models: models, blind: blind, parallel: parallel), as: CompareEvent.self)
    }
    struct VoteBody: Encodable { var slot: Int?
        func encode(to e: Encoder) throws { var c = e.container(keyedBy: K.self); try c.encode(slot, forKey: .slot) }
        enum K: String, CodingKey { case slot }
    }
    public func vote(_ id: String, slot: Int?) async throws -> VoteResult { try await send("POST", "/v1/compare/\(Self.pathSafe(id))/vote", body: VoteBody(slot: slot)) }
    public func scoreboard() async throws -> [ScoreRow] { (try await get("/v1/compare/scoreboard", as: ScoreList.self)).models }
    struct SynthBody: Encodable { var model: String; var prompt: String; var answers: [String] }
    public func synthesizeStream(model: String, prompt: String, answers: [String]) throws -> AsyncThrowingStream<DeltaEvent, Error> {
        try workspaceStream("/v1/compare/synthesize", body: SynthBody(model: model, prompt: prompt, answers: answers), as: DeltaEvent.self)
    }
}

// MARK: Deep research (Odysseus port)
extension BridgeClient {
    public struct ResearchBody: Encodable, Sendable {
        public var query: String; public var model: String; public var maxRounds: Int; public var maxTime: Int
        public var category: String?; public var continueFrom: String?
        public init(query: String, model: String, maxRounds: Int = 0, maxTime: Int = 300, category: String? = nil, continueFrom: String? = nil) {
            self.query = query; self.model = model; self.maxRounds = maxRounds; self.maxTime = maxTime; self.category = category; self.continueFrom = continueFrom
        }
    }
    public func startResearch(_ b: ResearchBody) async throws -> ResearchStarted { try await send("POST", "/v1/research", body: b) }
    public func researchLibrary() async throws -> [ResearchRow] { (try await get("/v1/research", as: ResearchLibrary.self)).reports }
    public func research(_ id: String) async throws -> ResearchReport { try await get("/v1/research/\(Self.pathSafe(id))") }
    struct RCancelled: Decodable { var cancelled: Bool }
    public func cancelResearch(_ id: String) async throws { let _: RCancelled = try await send("POST", "/v1/research/\(Self.pathSafe(id))/cancel") }
    struct RDeleted: Decodable { var deleted: String }
    public func deleteResearch(_ id: String) async throws { let _: RDeleted = try await send("DELETE", "/v1/research/\(Self.pathSafe(id))") }
}

// MARK: Model cookbook (Odysseus port)
extension BridgeClient {
    public func cookbook(useCase: String?, limit: Int = 30, fitOnly: Bool = true, sort: String = "score", fresh: Bool = false) async throws -> CookbookResult {
        var q = ["limit=\(limit)", "fit_only=\(fitOnly)", "sort=\(sort)", "fresh=\(fresh)"]
        if let u = useCase { q.append("use_case=\(u)") }
        return try await get("/v1/cookbook?" + q.joined(separator: "&"))
    }
    struct Prepared: Decodable { var downloadId: String }
    /// Registers the model with the download manager; the app then shows the usual consent sheet for that id.
    public func prepareCookbookDownload(_ tag: String) async throws -> String {
        (try await send("POST", "/v1/cookbook/\(Self.pathSafe(tag))/prepare", as: Prepared.self)).downloadId
    }
}

// MARK: Notes and checklists (Odysseus port)
extension BridgeClient {
    public struct KeepNoteBody: Encodable, Sendable {
        public var title: String; public var content: String?; public var color: String?; public var label: String?
        public var pinned: Bool; public var dueDate: String?; public var `repeat`: String
        public init(title: String, content: String?, color: String? = nil, label: String? = nil, pinned: Bool = false, dueDate: String? = nil, repeat: String = "none") {
            self.title = title; self.content = content; self.color = color; self.label = label; self.pinned = pinned; self.dueDate = dueDate; self.repeat = `repeat`
        }
    }
    /// Only the fields that are set are sent. Body edits (title/content) carry the updatedAt the app last saw.
    public struct KeepNotePatch: Encodable, Sendable {
        public var title: String?; public var content: String?; public var color: String??; public var label: String??
        public var pinned: Bool?; public var archived: Bool?; public var dueDate: String??; public var `repeat`: String?; public var baseUpdatedAt: String?
        public init(title: String? = nil, content: String? = nil, color: String?? = nil, label: String?? = nil, pinned: Bool? = nil, archived: Bool? = nil,
                    dueDate: String?? = nil, repeat: String? = nil, baseUpdatedAt: String? = nil) {
            self.title = title; self.content = content; self.color = color; self.label = label; self.pinned = pinned; self.archived = archived
            self.dueDate = dueDate; self.repeat = `repeat`; self.baseUpdatedAt = baseUpdatedAt
        }
        enum K: String, CodingKey { case title, content, color, label, pinned, archived, dueDate, `repeat`, baseUpdatedAt }
        public func encode(to e: Encoder) throws {
            var c = e.container(keyedBy: K.self)
            try c.encodeIfPresent(title, forKey: .title); try c.encodeIfPresent(content, forKey: .content)
            if let color { try c.encode(color, forKey: .color) }                  // .some(nil) clears it
            if let label { try c.encode(label, forKey: .label) }
            if let dueDate { try c.encode(dueDate, forKey: .dueDate) }
            try c.encodeIfPresent(pinned, forKey: .pinned); try c.encodeIfPresent(archived, forKey: .archived)
            try c.encodeIfPresent(`repeat`, forKey: .repeat); try c.encodeIfPresent(baseUpdatedAt, forKey: .baseUpdatedAt)
        }
    }
    public func notes(archived: Bool = false, query: String = "") async throws -> NotesList {
        let q = query.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
        return try await get("/v1/notes?archived=\(archived)&q=\(q)")
    }
    public func openTasks() async throws -> [OpenTask] { (try await get("/v1/notes/tasks", as: OpenTasks.self)).tasks }
    public func createNote(_ b: KeepNoteBody) async throws -> NoteRecord { try await send("POST", "/v1/notes", body: b) }
    public func updateNote(_ id: String, _ p: KeepNotePatch) async throws -> NoteRecord { try await send("PATCH", "/v1/notes/\(Self.pathSafe(id))", body: p) }
    struct NDeleted: Decodable { var deleted: String }
    public func deleteNote(_ id: String) async throws { let _: NDeleted = try await send("DELETE", "/v1/notes/\(Self.pathSafe(id))") }
    struct ToggleBody: Encodable { var text: String?; var done: Bool? }
    public func toggleNoteItem(_ id: String, index: Int, text: String, done: Bool) async throws -> NoteTaskResult {
        try await send("POST", "/v1/notes/\(Self.pathSafe(id))/items/\(index)/toggle", body: ToggleBody(text: text, done: done))
    }
    struct AppendBody: Encodable { var text: String; var indent: Int }
    public func appendNoteItem(_ id: String, text: String) async throws -> NoteTaskResult {
        try await send("POST", "/v1/notes/\(Self.pathSafe(id))/items", body: AppendBody(text: text, indent: 0))
    }
    public func noteVersions(_ id: String) async throws -> [NoteVersion] { (try await get("/v1/notes/\(Self.pathSafe(id))/versions", as: NoteVersions.self)).versions }
    public func restoreNoteVersion(_ id: String, version: String) async throws -> NoteRecord {
        try await send("POST", "/v1/notes/\(Self.pathSafe(id))/versions/\(Self.pathSafe(version))/restore")
    }
}

// MARK: Documents with AI edits (Odysseus port)
extension BridgeClient {
    struct DocCreateBody: Encodable { var title: String; var content: String; var language: String }
    struct DocSaveBody: Encodable { var title: String?; var content: String?; var language: String?; var baseVersion: Int? }
    struct DocAIBody: Encodable { var model: String; var instruction: String; var mode: String; var selection: String?; var baseVersion: Int }
    struct DocApplyBody: Encodable { var find: String; var replace: String; var baseVersion: Int }
    public func documents(archived: Bool = false) async throws -> [DocSummary] { (try await get("/v1/documents?archived=\(archived)", as: DocLibrary.self)).documents }
    public func document(_ id: String) async throws -> DocRecord { try await get("/v1/documents/\(Self.pathSafe(id))") }
    public func createDocument(title: String, content: String = "", language: String = "markdown") async throws -> DocRecord {
        try await send("POST", "/v1/documents", body: DocCreateBody(title: title, content: content, language: language))
    }
    public func saveDocument(_ id: String, title: String? = nil, content: String? = nil, language: String? = nil, baseVersion: Int?) async throws -> DocRecord {
        try await send("PUT", "/v1/documents/\(Self.pathSafe(id))", body: DocSaveBody(title: title, content: content, language: language, baseVersion: baseVersion))
    }
    struct DDeleted: Decodable { var deleted: String }
    public func deleteDocument(_ id: String) async throws { let _: DDeleted = try await send("DELETE", "/v1/documents/\(Self.pathSafe(id))") }
    public func documentVersions(_ id: String) async throws -> [DocVersionRow] { (try await get("/v1/documents/\(Self.pathSafe(id))/versions", as: DocVersions.self)).versions }
    public func restoreDocument(_ id: String, version n: Int) async throws -> DocRecord { try await send("POST", "/v1/documents/\(Self.pathSafe(id))/restore/\(n)") }
    public func applySuggestion(_ id: String, find: String, replace: String, baseVersion: Int) async throws -> DocRecord {
        try await send("POST", "/v1/documents/\(Self.pathSafe(id))/apply", body: DocApplyBody(find: find, replace: replace, baseVersion: baseVersion))
    }
    public func documentAIStream(_ id: String, model: String, instruction: String, suggest: Bool, selection: String? = nil, baseVersion: Int) throws -> AsyncThrowingStream<DocAIEvent, Error> {
        try workspaceStream("/v1/documents/\(Self.pathSafe(id))/ai", body: DocAIBody(model: model, instruction: instruction, mode: suggest ? "suggest" : "edit", selection: selection, baseVersion: baseVersion), as: DocAIEvent.self)
    }
}

// MARK: Email (Odysseus port)
extension BridgeClient {
    public struct MailAccountBody: Encodable, Sendable {
        public var imapHost: String; public var imapPort: Int; public var smtpHost: String; public var smtpPort: Int
        public var smtpSecurity: String; public var username: String; public var fromAddress: String; public var displayName: String
        public var password: String?                     // the bridge keeps it only in the Keychain
        public init(imapHost: String, imapPort: Int = 993, smtpHost: String, smtpPort: Int = 465, smtpSecurity: String = "ssl",
                    username: String, fromAddress: String = "", displayName: String = "", password: String?) {
            self.imapHost = imapHost; self.imapPort = imapPort; self.smtpHost = smtpHost; self.smtpPort = smtpPort; self.smtpSecurity = smtpSecurity
            self.username = username; self.fromAddress = fromAddress; self.displayName = displayName; self.password = password
        }
    }
    public struct MailCompose: Encodable, Sendable {
        public var to: String; public var cc: String; public var subject: String; public var body: String
        public var inReplyTo: String; public var references: String
        public init(to: String, cc: String = "", subject: String, body: String, inReplyTo: String = "", references: String = "") {
            self.to = to; self.cc = cc; self.subject = subject; self.body = body; self.inReplyTo = inReplyTo; self.references = references
        }
    }
    struct MailSend: Encodable { var to, cc, subject, body, inReplyTo, references: String; var confirm: Bool }
    struct MailModelBody: Encodable { var model: String }
    struct MailReplyBody: Encodable { var model: String; var hint: String; var style: String }
    struct MailTriageBody: Encodable { var model: String?; var limit: Int; var rules: String }
    struct MailFlag: Encodable { var flag: String; var on: Bool }
    struct MailOK: Decodable { var ok: Bool }
    public struct MailTestResult: Decodable, Sendable { public var ok: Bool; public var messages: Int }
    public struct MailSendResult: Decodable, Sendable { public var sent: Bool; public var recipients: [String] }
    struct MailSummaryOut: Decodable { var summary: String }
    struct MailDraftOut: Decodable { var saved: Bool; var folder: String }

    public func mailAccount() async throws -> MailAccount { try await get("/v1/mail/account") }
    public func saveMailAccount(_ b: MailAccountBody) async throws -> MailAccount { try await send("PUT", "/v1/mail/account", body: b) }
    public func forgetMailAccount() async throws { let _: MailOK = try await send("DELETE", "/v1/mail/account") }
    public func testMailAccount() async throws -> MailTestResult { try await send("POST", "/v1/mail/account/test") }
    public func mailMessages(limit: Int = 40) async throws -> [MailSummary] { (try await get("/v1/mail/messages?limit=\(limit)", as: MailList.self)).messages }
    public func mailMessage(_ uid: String) async throws -> MailMessage { try await get("/v1/mail/messages/\(Self.pathSafe(uid))") }
    public func setMailFlag(_ uid: String, flag: String, on: Bool) async throws {
        let _: MailOK = try await send("POST", "/v1/mail/messages/\(Self.pathSafe(uid))/flag", body: MailFlag(flag: flag, on: on))
    }
    public func triageMail(model: String?, limit: Int = 40, rules: String = "") async throws -> MailTriageResult {
        try await send("POST", "/v1/mail/triage", body: MailTriageBody(model: model, limit: limit, rules: rules))
    }
    public func summarizeMail(_ uid: String, model: String) async throws -> String {
        (try await send("POST", "/v1/mail/messages/\(Self.pathSafe(uid))/summary", body: MailModelBody(model: model), as: MailSummaryOut.self)).summary
    }
    public func draftMailReply(_ uid: String, model: String, hint: String = "", style: String = "") async throws -> MailReplyDraft {
        try await send("POST", "/v1/mail/messages/\(Self.pathSafe(uid))/reply", body: MailReplyBody(model: model, hint: hint, style: style))
    }
    /// Saves to the account's Drafts folder.
    public func saveMailDraft(_ m: MailCompose) async throws -> String { (try await send("POST", "/v1/mail/drafts", body: m, as: MailDraftOut.self)).folder }
    /// Call only from the user's own confirmed Send action.
    public func sendMail(_ m: MailCompose) async throws -> MailSendResult {
        try await send("POST", "/v1/mail/send", body: MailSend(to: m.to, cc: m.cc, subject: m.subject, body: m.body, inReplyTo: m.inReplyTo, references: m.references, confirm: true))
    }
}

// MARK: Remote access (Odysseus companion port)
extension BridgeClient {
    struct CompanionConfig: Encodable { var enabled: Bool; var port: Int? }
    struct CompanionPairBody: Encodable { var name: String; var host: String? }
    struct CompanionRemoved: Decodable { var removed: String }
    public func companionStatus() async throws -> CompanionStatus { try await get("/v1/companion") }
    public func setCompanion(enabled: Bool, port: Int? = nil) async throws -> CompanionStatus {
        try await send("PUT", "/v1/companion", body: CompanionConfig(enabled: enabled, port: port))
    }
    public func pairCompanion(name: String, host: String?) async throws -> CompanionPairing {
        try await send("POST", "/v1/companion/pair", body: CompanionPairBody(name: name, host: host))
    }
    public func removeCompanionDevice(_ id: String) async throws {
        let _: CompanionRemoved = try await send("DELETE", "/v1/companion/devices/\(Self.pathSafe(id))")
    }
}

// MARK: Calendar (Odysseus port; events are saved by the app into Calendar.app)
extension BridgeClient {
    struct CalendarParseBody: Encodable { var text: String; var model: String; var timezone: String; var now: String }
    public func parseEvent(_ text: String, model: String, zone: TimeZone = .current, now: Date = Date()) async throws -> ParsedEvent {
        let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.timeZone = zone; f.dateFormat = "EEEE yyyy-MM-dd HH:mm"
        return try await send("POST", "/v1/calendar/parse", body: CalendarParseBody(text: text, model: model, timezone: zone.identifier, now: f.string(from: now)))
    }
}
