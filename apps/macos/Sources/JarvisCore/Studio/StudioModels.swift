// SPDX-License-Identifier: Apache-2.0
// Agent studio: features borrowed from Hermes Agent (MIT) and Dodaios (Apache-2.0). Bridge side: services/python/src/jarvis_bridge/studio.
import Foundation

// MARK: System prompt + context files
public struct ContextFileRow: Codable, Sendable, Equatable, Identifiable {
    public var kind: String; public var label: String; public var path: String; public var chars: Int; public var status: String; public var loaded: Bool
    public var id: String { path }
}
public struct PromptConfig: Codable, Sendable, Equatable {
    public var enabled: Bool; public var projectFolder: String; public var contextFiles: Bool; public var contextMaxChars: Int; public var userModel: Bool
}
public struct PromptState: Codable, Sendable, Equatable {
    public var text: String; public var `default`: String; public var customised: Bool; public var config: PromptConfig
    public var preview: String; public var parts: [String: Int]; public var contextFiles: [ContextFileRow]; public var path: String
}

// MARK: Learned user model
public struct Trait: Codable, Sendable, Equatable, Identifiable {
    public var id: String; public var text: String; public var category: String; public var confidence: Double; public var evidence: Int
    public var source: String; public var pinned: Bool?
}
public struct UserModelSettings: Codable, Sendable, Equatable { public var auto: Bool; public var includeInChat: Bool }
public struct UserModelState: Codable, Sendable, Equatable {
    public var traits: [Trait]; public var rejected: [String]; public var lastRun: Double?; public var settings: UserModelSettings
}
public struct LearnResult: Codable, Sendable { public var added: Int; public var confirmed: Int; public var note: String? }

// MARK: History search + export
public struct HistoryHit: Codable, Sendable, Equatable, Identifiable {
    public var conversationId: String; public var source: String; public var title: String; public var messageIndex: Int
    public var role: String; public var timestamp: Double; public var model: String; public var snippet: String
    public var id: String { "\(source):\(conversationId):\(messageIndex)" }
}
public struct HistorySearch: Codable, Sendable { public var query: String; public var hits: [HistoryHit]; public var relaxed: Bool }
public struct HistorySummary: Codable, Sendable { public var summary: String; public var hits: Int; public var model: String? }
public struct HistoryExport: Codable, Sendable { public var jsonl: String; public var count: Int; public var format: String }

// MARK: Import from other agents
public struct ImportSource: Codable, Sendable, Identifiable, Equatable { public var id: String; public var label: String; public var found: Bool; public var path: String? }
public struct ImportItem: Codable, Sendable, Identifiable, Equatable {
    public var id: String; public var kind: String; public var title: String; public var detail: String; public var selected: Bool; public var text: String
    public var secretsStripped: [String]?
}
public struct ImportPreview: Codable, Sendable { public var source: String; public var found: Bool; public var items: [ImportItem]; public var notes: [String] }
public struct ImportRecord: Codable, Sendable, Identifiable, Equatable {
    public struct Item: Codable, Sendable, Equatable { public var kind: String; public var ref: String; public var title: String }
    public struct Failure: Codable, Sendable, Equatable { public var title: String; public var error: String }
    public var id: String; public var source: String; public var at: Double; public var items: [Item]; public var errors: [Failure]; public var reverted: Bool
}
public struct ImportSources: Codable, Sendable { public var sources: [ImportSource]; public var history: [ImportRecord] }

// MARK: Specialist agents
public struct Specialist: Codable, Sendable, Identifiable, Equatable, Hashable {
    public var id: String; public var name: String; public var description: String; public var icon: String; public var systemPrompt: String
    public var promptMode: String; public var model: String; public var projectFolder: String
}
public struct SpecialistTemplate: Codable, Sendable, Identifiable, Equatable { public var id: String; public var name: String; public var icon: String; public var description: String }
public struct SpecialistList: Codable, Sendable { public var agents: [Specialist]; public var templates: [SpecialistTemplate] }
public struct StoredMessage: Codable, Sendable, Equatable, Identifiable {
    public var id: String?; public var role: String; public var content: String; public var model: String?
    public var stableID: String { id ?? "\(role):\(content.hashValue)" }
    public init(id: String? = nil, role: String, content: String, model: String? = nil) { self.id = id; self.role = role; self.content = content; self.model = model }
}
public struct StoredChat: Codable, Sendable, Equatable { public var messages: [StoredMessage] }
public struct OutputRow: Codable, Sendable, Identifiable, Equatable {
    public var id: String; public var kind: String; public var title: String; public var created: Double?; public var `where`: String?; public var chars: Int?
    public var agentId: String?; public var path: String?
}
public struct SpecialistDetail: Codable, Sendable { public var agent: Specialist; public var chat: StoredChat; public var outputs: [OutputRow] }
public struct OutputList: Codable, Sendable { public var outputs: [OutputRow] }
public struct OutputText: Codable, Sendable { public var text: String }
public struct AgentStreamEvent: Codable, Sendable { public var delta: String?; public var model: String?; public var notice: String?; public var error: [String: JSONValue]?
    public var approval: [String: JSONValue]?; public var done: Bool? }

// MARK: Built for you
public struct Proposal: Codable, Sendable, Identifiable, Equatable {
    public struct Artefact: Codable, Sendable, Equatable { public var kind: String; public var ref: String }
    public var id: String; public var kind: String; public var title: String; public var reason: String; public var examples: [String]
    public var state: String; public var artefact: Artefact?
}
public struct OnOffState: Codable, Sendable, Equatable { public var enabled: Bool }
public struct ProposalList: Codable, Sendable { public var proposals: [Proposal]; public var settings: OnOffState }

// MARK: Marketplace
public struct MarketSettings: Codable, Sendable, Equatable { public var catalogAllowed: Bool; public var catalogUrl: String; public var offline: Bool }
public struct MarketItem: Codable, Sendable, Identifiable, Equatable {
    public var key: String; public var kind: String; public var name: String; public var title: String; public var description: String?
    public var publisher: String?; public var version: String?; public var sourceUrl: String?; public var installed: Bool?
    public var id: String { key }
}
public struct MarketCatalog: Codable, Sendable { public var allowed: Bool; public var items: [MarketItem]; public var note: String? }
public struct MarketPreviewItem: Codable, Sendable, Identifiable, Equatable {
    public var key: String; public var kind: String; public var name: String; public var title: String; public var description: String?
    public var content: String?; public var willAdd: [String]?; public var warnings: [String]?
    public var id: String { key }
}
public struct MarketPreview: Codable, Sendable { public var previewId: String; public var items: [MarketPreviewItem] }
public struct MarketInstall: Codable, Sendable, Identifiable, Equatable { public var id: String; public var key: String; public var title: String; public var kind: String; public var at: Double; public var removed: Double? }
public struct MarketInstalls: Codable, Sendable { public var installs: [MarketInstall] }
public struct MarketInstallResult: Codable, Sendable { public var installed: [MarketInstall]; public var errors: [[String: String]] }

// MARK: Studio settings, backends, subscriptions
public struct StudioSettings: Codable, Sendable, Equatable {
    public var scripts: Bool; public var cliClaude: Bool; public var cliCodex: Bool; public var cliSharePersonal: Bool; public var defaultModel: String
}
public struct BackendSettings: Codable, Sendable, Equatable {
    public var backend: String; public var dockerImage: String; public var dockerNetwork: Bool; public var dockerMemoryMb: Int
    public var sshTarget: String; public var sshPort: Int; public var sshDir: String
}
public struct CheckResult: Codable, Sendable { public var ok: Bool; public var detail: String }
public struct CliStatus: Codable, Sendable, Identifiable, Equatable {
    public var id: String; public var key: String; public var label: String; public var installed: Bool; public var loggedIn: Bool?; public var detail: String; public var enabled: Bool?
}
public struct Subscriptions: Codable, Sendable { public var clis: [CliStatus]; public var sharePersonal: Bool }

// MARK: Coding panes
public struct CodingAgent: Codable, Sendable, Identifiable, Equatable { public var id: String; public var label: String; public var installed: Bool; public var localModels: Bool }
public struct LocalEndpoint: Codable, Sendable, Equatable { public var key: String; public var kind: String; public var baseUrl: String }
public struct CodingAgents: Codable, Sendable { public var agents: [CodingAgent]; public var models: [LocalEndpoint] }
public struct CodingPane: Codable, Sendable, Identifiable, Equatable {
    public var id: String; public var agent: String; public var label: String; public var project: String; public var worktree: String
    public var branch: String; public var base: String; public var model: String; public var state: String; public var seq: Int
}
public struct CodingPanes: Codable, Sendable { public var panes: [CodingPane] }
public struct PaneLine: Codable, Sendable, Identifiable, Equatable { public var seq: Int; public var kind: String; public var text: String; public var id: Int { seq } }
public struct PaneLog: Codable, Sendable { public var pane: CodingPane; public var lines: [PaneLine] }
public struct PaneFile: Codable, Sendable, Identifiable, Equatable { public var path: String; public var status: String; public var id: String { path } }
public struct PaneStatus: Codable, Sendable { public var files: [PaneFile]; public var commits: [String] }
public struct PaneDiff: Codable, Sendable { public var diff: String; public var truncated: Bool }
public struct PaneFileText: Codable, Sendable, Identifiable { public var path: String; public var content: String; public var id: String { path } }
public struct GateResult: Codable, Sendable { public var needsApproval: Bool?; public var approvalId: String?; public var applied: Bool?; public var pushed: String?; public var pullRequest: String? }

// MARK: WhatsApp
public struct WhatsAppStatus: Codable, Sendable, Equatable {
    public var enabled: Bool; public var consented: Bool; public var allowed: [String]; public var installed: Bool; public var node: Bool; public var ffmpeg: Bool
    public var offline: Bool; public var running: Bool; public var state: String; public var qr: String?; public var me: String?; public var handled: Int; public var error: String?
    public var message: String?               // one plain sentence: what is happening and what to do next
    public var alwaysOn: Bool?                // false/nil: the bridge only connects while ArjunOS scans for knowledge
}

// MARK: Client
extension BridgeClient {
    struct StTextBody: Encodable { var text: String }
    struct StModelBody: Encodable { var model: String }

    // system prompt
    public func studioPrompt() async throws -> PromptState { try await get("/v1/studio/prompt") }
    public func saveStudioPrompt(_ text: String) async throws -> PromptState { try await send("PUT", "/v1/studio/prompt", body: StTextBody(text: text)) }
    public func resetStudioPrompt() async throws -> PromptState { try await send("POST", "/v1/studio/prompt/reset") }
    public struct PromptConfigPatch: Encodable, Sendable {
        public var enabled: Bool?; public var projectFolder: String?; public var contextFiles: Bool?; public var userModel: Bool?
        public init(enabled: Bool? = nil, projectFolder: String? = nil, contextFiles: Bool? = nil, userModel: Bool? = nil) {
            self.enabled = enabled; self.projectFolder = projectFolder; self.contextFiles = contextFiles; self.userModel = userModel
        }
    }
    public func configureStudioPrompt(_ p: PromptConfigPatch) async throws -> PromptState { try await send("PUT", "/v1/studio/prompt/config", body: p) }

    // learned user model
    public func userModel() async throws -> UserModelState { try await get("/v1/studio/user-model") }
    struct StUMSettings: Encodable { var auto: Bool?; var includeInChat: Bool? }
    public func setUserModel(auto: Bool? = nil, includeInChat: Bool? = nil) async throws -> UserModelState { try await send("PUT", "/v1/studio/user-model/settings", body: StUMSettings(auto: auto, includeInChat: includeInChat)) }
    struct StTraitBody: Encodable { var text: String; var category: String }
    public func addTrait(_ text: String, category: String = "other") async throws -> Trait { try await send("POST", "/v1/studio/user-model/traits", body: StTraitBody(text: text, category: category)) }
    struct StTraitPatch: Encodable { var text: String?; var pinned: Bool? }
    public func editTrait(_ id: String, text: String? = nil, pinned: Bool? = nil) async throws -> Trait { try await send("PATCH", "/v1/studio/user-model/traits/\(Self.pathSafe(id))", body: StTraitPatch(text: text, pinned: pinned)) }
    struct StRejected: Decodable { var rejected: String }
    public func rejectTrait(_ id: String) async throws { let _: StRejected = try await send("DELETE", "/v1/studio/user-model/traits/\(Self.pathSafe(id))") }
    public func learnUserModel(model: String = "") async throws -> LearnResult { try await send("POST", "/v1/studio/user-model/learn", body: StModelBody(model: model)) }

    // history
    public func searchHistory(_ q: String, role: String? = nil, sort: String = "relevance") async throws -> HistorySearch {
        var path = "/v1/studio/history/search?q=\(Self.pathSafe(q))&sort=\(sort)"
        if let role { path += "&role=\(role)" }
        return try await get(path)
    }
    struct StSummaryBody: Encodable { var query: String; var model: String }
    public func summariseHistory(_ q: String, model: String = "") async throws -> HistorySummary { try await send("POST", "/v1/studio/history/summary", body: StSummaryBody(query: q, model: model)) }
    struct StExportBody: Encodable { var ids: [String]; var includeSystemPrompt: Bool }
    public func exportTrajectories(ids: [String] = [], includeSystemPrompt: Bool) async throws -> HistoryExport {
        try await send("POST", "/v1/studio/history/export", body: StExportBody(ids: ids, includeSystemPrompt: includeSystemPrompt))
    }

    // import
    public func importSources() async throws -> ImportSources { try await get("/v1/studio/import/sources") }
    public func importPreview(_ source: String) async throws -> ImportPreview { try await get("/v1/studio/import/\(Self.pathSafe(source))/preview") }
    struct StIdsBody: Encodable { var ids: [String] }
    public func importApply(_ source: String, ids: [String]) async throws -> ImportRecord { try await send("POST", "/v1/studio/import/\(Self.pathSafe(source))/apply", body: StIdsBody(ids: ids)) }
    struct StReverted: Decodable { var reverted: String }
    public func importRevert(_ id: String) async throws { let _: StReverted = try await send("POST", "/v1/studio/import/\(Self.pathSafe(id))/revert") }

    // specialists
    public func specialists() async throws -> SpecialistList { try await get("/v1/studio/agents") }
    public struct SpecialistBody: Encodable, Sendable {
        public var name: String?; public var description: String?; public var systemPrompt: String?; public var promptMode: String?
        public var model: String?; public var projectFolder: String?; public var template: String?
        public init(name: String? = nil, description: String? = nil, systemPrompt: String? = nil, promptMode: String? = nil, model: String? = nil,
                    projectFolder: String? = nil, template: String? = nil) {
            self.name = name; self.description = description; self.systemPrompt = systemPrompt; self.promptMode = promptMode
            self.model = model; self.projectFolder = projectFolder; self.template = template
        }
    }
    public func createSpecialist(_ b: SpecialistBody) async throws -> Specialist { try await send("POST", "/v1/studio/agents", body: b) }
    public func updateSpecialist(_ id: String, _ b: SpecialistBody) async throws -> Specialist { try await send("PUT", "/v1/studio/agents/\(Self.pathSafe(id))", body: b) }
    struct StDeletedID: Decodable { var deleted: String }
    public func deleteSpecialist(_ id: String) async throws { let _: StDeletedID = try await send("DELETE", "/v1/studio/agents/\(Self.pathSafe(id))") }
    public func specialist(_ id: String) async throws -> SpecialistDetail { try await get("/v1/studio/agents/\(Self.pathSafe(id))") }
    struct StCleared: Decodable { var cleared: String }
    public func clearSpecialistChat(_ id: String) async throws { let _: StCleared = try await send("DELETE", "/v1/studio/agents/\(Self.pathSafe(id))/chat") }
    struct StAgentMsgBody: Encodable { var text: String; var model: String }
    public func specialistChat(_ id: String, text: String, model: String = "") throws -> AsyncThrowingStream<AgentStreamEvent, Error> {
        try workspaceStream("/v1/studio/agents/\(Self.pathSafe(id))/chat", body: StAgentMsgBody(text: text, model: model), as: AgentStreamEvent.self)
    }
    struct StOutputBody: Encodable { var title: String; var text: String }
    public func saveSpecialistOutput(_ id: String, title: String, text: String) async throws -> OutputRow { try await send("POST", "/v1/studio/agents/\(Self.pathSafe(id))/outputs", body: StOutputBody(title: title, text: text)) }

    // outputs
    public func outputs(kind: String = "", q: String = "") async throws -> [OutputRow] { (try await get("/v1/studio/outputs?kind=\(kind)&q=\(Self.pathSafe(q))", as: OutputList.self)).outputs }
    public func outputText(_ id: String) async throws -> String { (try await get("/v1/studio/outputs/\(Self.pathSafe(id))", as: OutputText.self)).text }
    public func outputFileText(_ path: String) async throws -> String { (try await get("/v1/studio/outputs-file?path=\(Self.pathSafe(path))", as: OutputText.self)).text }
    public func deleteOutput(_ id: String) async throws { let _: StDeletedID = try await send("DELETE", "/v1/studio/outputs/\(Self.pathSafe(id))") }

    // built for you
    public func proposals() async throws -> ProposalList { try await get("/v1/studio/built") }
    struct StScanResult2: Decodable { var new: Int? }
    @discardableResult public func scanProposals() async throws -> Int { (try await send("POST", "/v1/studio/built/scan", as: StScanResult2.self)).new ?? 0 }
    public func actOnProposal(_ id: String, _ action: String) async throws -> Proposal { try await send("POST", "/v1/studio/built/\(Self.pathSafe(id))/\(action)") }
    struct StEnabledBody: Encodable { var enabled: Bool }
    public func setProposalsEnabled(_ on: Bool) async throws { let _: OnOffState = try await send("PUT", "/v1/studio/built/settings", body: StEnabledBody(enabled: on)) }

    // marketplace
    public func marketSettings() async throws -> MarketSettings { try await get("/v1/studio/market/settings") }
    struct StMarketCfgBody: Encodable { var catalogAllowed: Bool? }
    public func setMarketAllowed(_ on: Bool) async throws -> MarketSettings { try await send("PUT", "/v1/studio/market/settings", body: StMarketCfgBody(catalogAllowed: on)) }
    public func marketCatalog(refresh: Bool) async throws -> MarketCatalog { try await get("/v1/studio/market/catalog?refresh=\(refresh)") }
    struct StPreviewBody: Encodable { var key: String?; var git: String?; var folder: String? }
    public func marketPreview(key: String? = nil, git: String? = nil, folder: String? = nil) async throws -> MarketPreview {
        try await send("POST", "/v1/studio/market/preview", body: StPreviewBody(key: key, git: git, folder: folder))
    }
    struct StInstallBody: Encodable { var previewId: String; var keys: [String]; var approved: Bool }
    public func marketInstall(previewId: String, keys: [String]) async throws -> MarketInstallResult {
        try await send("POST", "/v1/studio/market/install", body: StInstallBody(previewId: previewId, keys: keys, approved: true))
    }
    public func marketInstalls() async throws -> [MarketInstall] { (try await get("/v1/studio/market/installs", as: MarketInstalls.self)).installs }
    struct StUninstalled: Decodable { var uninstalled: String }
    public func marketUninstall(_ id: String) async throws { let _: StUninstalled = try await send("POST", "/v1/studio/market/installs/\(Self.pathSafe(id))/uninstall") }

    // studio settings, backends, subscriptions
    public func studioSettings() async throws -> StudioSettings { try await get("/v1/studio/settings") }
    public struct StudioPatch: Encodable, Sendable {
        public var scripts: Bool?; public var cliClaude: Bool?; public var cliCodex: Bool?; public var cliSharePersonal: Bool?; public var defaultModel: String?
        public init(scripts: Bool? = nil, cliClaude: Bool? = nil, cliCodex: Bool? = nil, cliSharePersonal: Bool? = nil, defaultModel: String? = nil) {
            self.scripts = scripts; self.cliClaude = cliClaude; self.cliCodex = cliCodex; self.cliSharePersonal = cliSharePersonal; self.defaultModel = defaultModel
        }
    }
    public func updateStudioSettings(_ p: StudioPatch) async throws -> StudioSettings { try await send("PUT", "/v1/studio/settings", body: p) }
    public func backends() async throws -> BackendSettings { try await get("/v1/studio/backends") }
    public func updateBackends(_ b: BackendSettings) async throws -> BackendSettings { try await send("PUT", "/v1/studio/backends", body: b) }
    public func checkBackend() async throws -> CheckResult { try await send("POST", "/v1/studio/backends/check") }
    public func subscriptions() async throws -> Subscriptions { try await get("/v1/studio/subscriptions") }

    // coding panes
    public func codingAgents() async throws -> CodingAgents { try await get("/v1/studio/coding/agents") }
    public func codingPanes() async throws -> [CodingPane] { (try await get("/v1/studio/coding/panes", as: CodingPanes.self)).panes }
    struct StPaneBody: Encodable { var project: String; var agent: String; var model: String }
    public func openPane(project: String, agent: String, model: String) async throws -> CodingPane { try await send("POST", "/v1/studio/coding/panes", body: StPaneBody(project: project, agent: agent, model: model)) }
    struct StFolderBody: Encodable { var folder: String }
    struct StOK: Decodable { var ok: Bool }
    public func gitInit(_ folder: String) async throws { let _: StOK = try await send("POST", "/v1/studio/coding/git-init", body: StFolderBody(folder: folder)) }
    public func sendToPane(_ id: String, _ text: String) async throws -> CodingPane { try await send("POST", "/v1/studio/coding/panes/\(Self.pathSafe(id))/send", body: StTextBody(text: text)) }
    public func paneLog(_ id: String, since: Int) async throws -> PaneLog { try await get("/v1/studio/coding/panes/\(Self.pathSafe(id))/log?since=\(since)") }
    public func stopPane(_ id: String) async throws -> CodingPane { try await send("POST", "/v1/studio/coding/panes/\(Self.pathSafe(id))/stop") }
    struct StClosed: Decodable { var closed: String }
    public func closePane(_ id: String, deleteBranch: Bool) async throws { let _: StClosed = try await send("DELETE", "/v1/studio/coding/panes/\(Self.pathSafe(id))?delete_branch=\(deleteBranch)") }
    public func paneStatus(_ id: String) async throws -> PaneStatus { try await get("/v1/studio/coding/panes/\(Self.pathSafe(id))/status") }
    public func paneDiff(_ id: String, path: String? = nil) async throws -> PaneDiff {
        try await get("/v1/studio/coding/panes/\(Self.pathSafe(id))/diff" + (path.map { "?path=\(Self.pathSafe($0))" } ?? ""))
    }
    public func paneFile(_ id: String, path: String) async throws -> PaneFileText { try await get("/v1/studio/coding/panes/\(Self.pathSafe(id))/file?path=\(Self.pathSafe(path))") }
    struct StFileBody: Encodable { var path: String; var content: String }
    struct StSaved: Decodable { var saved: Bool }
    public func savePaneFile(_ id: String, path: String, content: String) async throws { let _: StSaved = try await send("PUT", "/v1/studio/coding/panes/\(Self.pathSafe(id))/file", body: StFileBody(path: path, content: content)) }
    struct StCommitBody: Encodable { var message: String }
    public func commitPane(_ id: String, message: String) async throws -> PaneStatus { try await send("POST", "/v1/studio/coding/panes/\(Self.pathSafe(id))/commit", body: StCommitBody(message: message)) }
    struct StGateBody: Encodable { var approvalId: String? }
    public func applyPane(_ id: String, approvalId: String? = nil) async throws -> GateResult { try await send("POST", "/v1/studio/coding/panes/\(Self.pathSafe(id))/apply", body: StGateBody(approvalId: approvalId)) }
    struct StPushBody: Encodable { var approvalId: String?; var pullRequest: Bool; var title: String; var body: String }
    public func pushPane(_ id: String, approvalId: String? = nil, pullRequest: Bool, title: String = "", body: String = "") async throws -> GateResult {
        try await send("POST", "/v1/studio/coding/panes/\(Self.pathSafe(id))/push", body: StPushBody(approvalId: approvalId, pullRequest: pullRequest, title: title, body: body))
    }

    // WhatsApp
    public func whatsapp() async throws -> WhatsAppStatus { try await get("/v1/studio/whatsapp") }
    struct StWABody: Encodable { var enabled: Bool?; var consented: Bool?; var allowed: [String]?; var alwaysOn: Bool? }
    public func setWhatsApp(enabled: Bool? = nil, consented: Bool? = nil, allowed: [String]? = nil, alwaysOn: Bool? = nil) async throws -> WhatsAppStatus {
        try await send("PUT", "/v1/studio/whatsapp/settings", body: StWABody(enabled: enabled, consented: consented, allowed: allowed, alwaysOn: alwaysOn))
    }
    struct StConsentBody2: Encodable { var consent: Bool }
    public func installWhatsApp() async throws -> WhatsAppStatus { try await send("POST", "/v1/studio/whatsapp/install", body: StConsentBody2(consent: true)) }
    public func logoutWhatsApp() async throws -> WhatsAppStatus { try await send("POST", "/v1/studio/whatsapp/logout") }
}
