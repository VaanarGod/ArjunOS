import Foundation

/// API calls for the features added after the first release. Kept apart from BridgeClient.swift so each feature's calls live together.
extension BridgeClient {
    // MARK: Semantic search
    public func semanticStatus() async throws -> SemanticStatus { try await get("/v1/semantic/status") }
    public func semanticModels() async throws -> [SemanticModelInfo] { (try await get("/v1/semantic/models", as: SemanticModelList.self)).models }
    @discardableResult public func applySemantic() async throws -> SemanticStatus { try await send("POST", "/v1/semantic/apply") }
    @discardableResult public func reindexSemantic() async throws -> SemanticStatus { try await send("POST", "/v1/semantic/reindex") }
    struct SemanticSettingsBody: Encodable { var semanticSearch: String?; var embeddingModel: String? }
    @discardableResult
    public func updateSemanticSettings(mode: String? = nil, model: String? = nil) async throws -> AppSettings {
        try await send("PUT", "/v1/settings", body: SemanticSettingsBody(semanticSearch: mode, embeddingModel: model))
    }

    // MARK: Downloads (consent-gated; the bridge refuses without consent and in offline mode)
    public func downloads() async throws -> DownloadsOverview { try await get("/v1/downloads") }
    struct ConsentBody: Encodable { var consent: Bool }
    @discardableResult
    public func startDownload(_ id: String) async throws -> DownloadJob {
        try await send("POST", "/v1/downloads/\(Self.pathSafe(id))/start", body: ConsentBody(consent: true))
    }
    public struct CancelResult: Codable, Sendable { public var cancelled: Bool }
    @discardableResult public func cancelDownload(_ id: String) async throws -> Bool {
        (try await send("POST", "/v1/downloads/\(Self.pathSafe(id))/cancel", as: CancelResult.self)).cancelled
    }
    public struct DeleteResult: Codable, Sendable { public var deleted: String }
    public func deleteDownload(_ id: String) async throws { let _: DeleteResult = try await send("DELETE", "/v1/downloads/\(Self.pathSafe(id))") }

    static func pathSafe(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters: CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "-._~"))) ?? s
    }
}

extension BridgeClient {
    // MARK: Knowledge sources
    public func knowledgeSettings() async throws -> KnowledgeSettings { try await get("/v1/settings") }
    @discardableResult
    public func updateKnowledgeSettings(_ patch: KnowledgeSettingsPatch) async throws -> KnowledgeSettings { try await send("PUT", "/v1/settings", body: patch) }
    public func iMessageChats() async throws -> [KnowledgeChat] { (try await get("/v1/knowledge/imessage/chats", as: KnowledgeChatList.self)).chats }
    public func whatsAppChats() async throws -> [KnowledgeChat] { (try await get("/v1/knowledge/whatsapp/chats", as: KnowledgeChatList.self)).chats }
    public func knowledgeSourceCheck() async throws -> [KnowledgeSourceCheck] { (try await get("/v1/knowledge/sources/check", as: KnowledgeSourceCheckList.self)).sources }
}

extension BridgeClient {
    // MARK: Scanned PDFs
    public func visionStatus() async throws -> VisionStatus { try await get("/v1/vision/status") }
    /// Sends the PDF's bytes; the bridge reads its scanned pages with a vision model on this Mac. Slow: one model call per page.
    public func ocrPDF(name: String, data: Data) async throws -> OCRResult {
        var req = makeRequest("/v1/files/ocr", method: "POST", body: nil, timeout: 900)
        req.httpBody = data
        req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        req.setValue(Self.pathSafe(name), forHTTPHeaderField: "X-Filename")
        let (body, resp): (Data, URLResponse)
        do { (body, resp) = try await session.data(for: req) } catch { throw BridgeClient.bridgeError(error) }
        guard let http = resp as? HTTPURLResponse else { throw BridgeError.transport("non-HTTP response") }
        guard (200..<300).contains(http.statusCode) else {
            let msg = (try? JSONSerialization.jsonObject(with: body) as? [String: Any]).flatMap { ($0["detail"] ?? $0["error"]) as? String } ?? "request failed"
            throw BridgeError.http(status: http.statusCode, message: msg)
        }
        do { return try decoder.decode(OCRResult.self, from: body) } catch { throw BridgeError.decoding(String(describing: error)) }
    }
    struct OCRSettingsBody: Encodable { var ocrMode: String?; var ocrModel: String?; var ocrMaxPages: Int? }
    @discardableResult
    public func updateOCRSettings(mode: String? = nil, model: String? = nil, maxPages: Int? = nil) async throws -> AppSettings {
        try await send("PUT", "/v1/settings", body: OCRSettingsBody(ocrMode: mode, ocrModel: model, ocrMaxPages: maxPages))
    }
}

extension BridgeClient {
    struct OCRModelOnly: Decodable { var ocrModel: String }
    /// The saved vision-model choice ("" = automatic).
    public func ocrModelChoice() async throws -> String { (try await get("/v1/settings", as: OCRModelOnly.self)).ocrModel }
}

extension BridgeClient {
    // MARK: Routines
    public func routines() async throws -> RoutineList { try await get("/v1/routines") }
    public func createRoutine(_ d: RoutineDraft) async throws -> RoutineItem { try await send("POST", "/v1/routines", body: d) }
    public func updateRoutine(_ id: String, _ d: RoutineDraft) async throws -> RoutineItem { try await send("PUT", "/v1/routines/\(Self.pathSafe(id))", body: d) }
    public func deleteRoutine(_ id: String) async throws { let _: DeleteResult = try await send("DELETE", "/v1/routines/\(Self.pathSafe(id))") }
    public func runRoutine(_ id: String) async throws -> RoutineRunResult { try await send("POST", "/v1/routines/\(Self.pathSafe(id))/run") }
    public struct PausedResult: Codable, Sendable { public var paused: Bool }
    @discardableResult public func setRoutinesPaused(_ on: Bool) async throws -> Bool {
        (try await send("POST", on ? "/v1/routines/pause" : "/v1/routines/resume", as: PausedResult.self)).paused
    }
    public func routineNotifications(undelivered: Bool = false, limit: Int = 50) async throws -> [RoutineNotification] {
        (try await get("/v1/routines/notifications?undelivered=\(undelivered)&limit=\(limit)", as: RoutineNotificationList.self)).notifications
    }
    public struct DeliveredResult: Codable, Sendable { public var delivered: String }
    public func markNotificationDelivered(_ id: String) async throws { let _: DeliveredResult = try await send("POST", "/v1/routines/notifications/\(Self.pathSafe(id))/delivered") }
    public struct ClearedResult: Codable, Sendable { public var cleared: Int }
    public func clearRoutineNotifications() async throws { let _: ClearedResult = try await send("POST", "/v1/routines/notifications/clear") }
}

extension BridgeClient {
    // MARK: Context window
    public func contextInfo(endpoint: String, model: String) async throws -> ContextInfo {
        var allowed = CharacterSet.urlQueryAllowed; allowed.remove(charactersIn: "&=+?#")
        return try await get("/v1/context?endpoint=\(endpoint.addingPercentEncoding(withAllowedCharacters: allowed) ?? endpoint)&model=\(model.addingPercentEncoding(withAllowedCharacters: allowed) ?? model)")
    }
    struct ContextSettingsBody: Encodable { var contextMaxTokens: Int }
    /// Compact: the model summarises `messages` (the earlier turns of a chat) so the chat fits its context window again.
    public struct CompactResult: Codable, Sendable, Equatable { public var summary: String; public var charsBefore: Int; public var charsAfter: Int }
    public func compactChat(endpoint: String, model: String, messages: [ChatMessage]) async throws -> CompactResult {
        try await send("POST", "/v1/chat/compact", body: ChatBody(endpoint: endpoint, model: model,
                                                                 messages: messages.map { .init(role: $0.role, content: $0.content, attachments: nil) }))
    }
    struct ContextMaxOnly: Decodable { var contextMaxTokens: Int }
    public func contextMaxTokens() async throws -> Int { (try await get("/v1/settings", as: ContextMaxOnly.self)).contextMaxTokens }
    public func setContextMaxTokens(_ n: Int) async throws { let _: ContextMaxOnly = try await send("PUT", "/v1/settings", body: ContextSettingsBody(contextMaxTokens: n)) }

    // MARK: Thinking (reasoning models think before answering; off by default because it is 2-3x slower)
    struct ThinkingOnly: Codable { var chatThinking: Bool? }
    public func chatThinking() async throws -> Bool { (try await get("/v1/settings", as: ThinkingOnly.self)).chatThinking ?? false }
    public func setChatThinking(_ on: Bool) async throws { let _: ThinkingOnly = try await send("PUT", "/v1/settings", body: ThinkingOnly(chatThinking: on)) }
}

extension BridgeClient {
    // MARK: MCP secrets in the Keychain
    struct MCPSecretCount: Decodable { var name: String; var keychainSecrets: Int? }
    /// Server name -> how many of its credentials are kept in the macOS Keychain (the server files hold only references).
    public func mcpKeychainCounts() async throws -> [String: Int] {
        let rows = try await get("/v1/mcp/servers", as: [MCPSecretCount].self)
        return Dictionary(rows.map { ($0.name, $0.keychainSecrets ?? 0) }, uniquingKeysWith: { a, _ in a })
    }
}

extension BridgeClient {
    // MARK: Voice
    public func voiceStatus() async throws -> VoiceStatus { try await get("/v1/voice/status") }
    public func transcribe(wav: Data, engine: String?) async throws -> TranscriptResult {
        var req = makeRequest("/v1/voice/transcribe", method: "POST", body: nil, timeout: 240)
        req.httpBody = wav
        req.setValue("audio/wav", forHTTPHeaderField: "Content-Type")
        if let engine { req.setValue(engine, forHTTPHeaderField: "X-Engine") }
        let (body, http) = try await rawSend(req)
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(body, http) }
        do { return try decoder.decode(TranscriptResult.self, from: body) } catch { throw BridgeError.decoding(String(describing: error)) }
    }
    struct SpeakBody: Encodable { var text: String; var voice: String? }
    /// WAV audio of `text` in the active local voice (Kokoro or Piper); `voice` tries that Kokoro voice instead (a preview).
    public func speak(_ text: String, voice: String? = nil) async throws -> Data {
        let req = makeRequest("/v1/voice/speak", method: "POST", body: try encoder.encode(SpeakBody(text: text, voice: voice)), timeout: 180)
        let (body, http) = try await rawSend(req)
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(body, http) }
        return body
    }
    struct VoiceSettingsBody: Encodable {
        var voiceStt: String?; var voiceTts: String?; var voiceSpeakReplies: Bool?; var voiceWhisperModel: String?
        var voiceKokoroVoice: String?; var voiceKokoroList: [String]?; var voiceSpeed: Double?
    }
    @discardableResult
    public func updateVoiceSettings(stt: String? = nil, tts: String? = nil, speakReplies: Bool? = nil, whisperModel: String? = nil,
                                    kokoroVoice: String? = nil, kokoroList: [String]? = nil, speed: Double? = nil) async throws -> AppSettings {
        try await send("PUT", "/v1/settings", body: VoiceSettingsBody(voiceStt: stt, voiceTts: tts, voiceSpeakReplies: speakReplies, voiceWhisperModel: whisperModel,
                                                                     voiceKokoroVoice: kokoroVoice, voiceKokoroList: kokoroList, voiceSpeed: speed))
    }

    private func rawSend(_ req: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (body, resp): (Data, URLResponse)
        do { (body, resp) = try await session.data(for: req) } catch { throw BridgeClient.bridgeError(error) }
        guard let http = resp as? HTTPURLResponse else { throw BridgeError.transport("non-HTTP response") }
        return (body, http)
    }
    static func httpError(_ body: Data, _ http: HTTPURLResponse) -> BridgeError {
        let msg = (try? JSONSerialization.jsonObject(with: body) as? [String: Any]).flatMap { ($0["detail"] ?? $0["error"]) as? String } ?? "request failed"
        return .http(status: http.statusCode, message: msg)
    }
}
