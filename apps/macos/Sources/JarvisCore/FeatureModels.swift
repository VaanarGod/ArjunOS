import Foundation

// Wire types for the features added after the first release (semantic search, downloads, ...).
// Decoded with .convertFromSnakeCase like everything else from the bridge; unknown keys are ignored.

// MARK: - Semantic search

public struct SemanticStatus: Codable, Sendable, Equatable {
    public struct MemoryStats: Codable, Sendable, Equatable { public var embedded: Int; public var pending: Int; public var failed: Int; public var model: String? }
    public struct IndexStats: Codable, Sendable, Equatable { public var chunks: Int; public var vectors: Int; public var pending: Int }
    public var mode: String                 // off | auto
    public var state: String                // off | on | no_model | model_missing | error
    public var detail: String
    public var offer: String?               // a download id the app may offer (with consent) when no embedding model is installed
    public var chosen: String               // the saved choice: "" = automatic
    public var model: String?               // "endpoint|model" in use
    public var modelName: String?
    public var autoPicked: Bool
    public var available: Bool
    public var dims: Int?
    public var lastError: String?
    public var memory: MemoryStats
    public var indexes: [String: IndexStats?]

    /// One line for the settings row.
    public var summary: String {
        switch state {
        case "on":
            let idx = indexes.values.compactMap { $0 }
            let pending = memory.pending + idx.reduce(0) { $0 + $1.pending }
            let done = memory.embedded + idx.reduce(0) { $0 + $1.vectors }
            return pending > 0 ? "\(detail) Indexing… \(done) done, \(pending) to go." : "\(detail) \(done) items indexed."
        default: return detail
        }
    }
}

public struct SemanticModelInfo: Codable, Sendable, Equatable, Identifiable {
    public var ref: String; public var id: String; public var size: Int?; public var endpoint: String
}
public struct SemanticModelList: Codable, Sendable { public var models: [SemanticModelInfo] }

// MARK: - Downloads

public struct DownloadJob: Codable, Sendable, Equatable {
    public var item: String
    public var state: String                // queued | running | verifying | done | failed | cancelled
    public var doneBytes: Int
    public var totalBytes: Int?
    public var status: String
    public var error: String?
    public var fraction: Double? { totalBytes.flatMap { $0 > 0 ? min(1, Double(doneBytes) / Double($0)) : nil } }
    public var active: Bool { state == "queued" || state == "running" || state == "verifying" }
}

public struct DownloadItem: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var kind: String                 // ollama | file | archive
    public var title: String
    public var purpose: String
    public var license: String
    public var size: Int
    public var model: String
    public var url: String
    public var homepage: String
    public var note: String
    public var minRamGb: Double
    public var installed: Bool
    public var storedAt: String
    public var job: DownloadJob?

    public var source: String {
        if kind == "ollama" { return "Ollama library (pulled by Ollama on this Mac)" }
        return URL(string: url)?.host ?? url
    }
}

public struct DownloadsOverview: Codable, Sendable, Equatable {
    public var items: [DownloadItem]
    public var offline: Bool
    public var modelsDir: String
    public var ollama: Bool
}

public enum ByteText {
    /// "274 MB", "2.5 GB": decimal units, like Finder.
    public static func of(_ n: Int) -> String {
        let b = Double(n)
        if b >= 1e9 { return String(format: "%.1f GB", b / 1e9) }
        if b >= 1e6 { return String(format: "%.0f MB", b / 1e6) }
        if b >= 1e3 { return String(format: "%.0f KB", b / 1e3) }
        return "\(n) bytes"
    }
}

// MARK: - Knowledge sources (Settings → Knowledge sources)

/// The knowledge-base part of GET /v1/settings.
public struct KnowledgeSettings: Codable, Sendable, Equatable {
    public var knowledgeEnabled: Bool
    public var knowledgeConsented: Bool
    public var knowledgePath: String
    public var knowledgeImessage: Bool
    public var knowledgeImessageChats: [String]
    public var knowledgeWhatsapp: Bool
    public var knowledgeWhatsappChats: [String]
    public var knowledgeNotes: Bool
    public var knowledgePhotos: Bool?            // photos the app exported with PhotoKit (Knowledge/PhotosExport.swift)
    public var knowledgePhotosDays: Int?
    public var knowledgeImessageDays: Int
    public var knowledgeFolders: [String]
    public var knowledgeModel: String
    public var knowledgeAutoContext: Bool
    public var knowledgeContextChars: Int
    public var knowledgeSchedule: String
    public var knowledgeScheduleHour: Int
    public var knowledgeScheduleIntervalHours: Int
    public var knowledgeScheduleAcOnly: Bool
    public var knowledgeScheduleMinFreeMb: Int
    public var knowledgeMaxItemsPerRun: Int
}

/// A partial update: nil fields are left out of the request, so only what changes is sent.
public struct KnowledgeSettingsPatch: Encodable, Sendable, Equatable {
    public var knowledgeEnabled: Bool?
    public var knowledgeConsented: Bool?
    public var knowledgePath: String?
    public var knowledgeImessage: Bool?
    public var knowledgeImessageChats: [String]?
    public var knowledgeWhatsapp: Bool?
    public var knowledgeWhatsappChats: [String]?
    public var knowledgeNotes: Bool?
    public var knowledgePhotos: Bool?
    public var knowledgePhotosDays: Int?
    public var knowledgeImessageDays: Int?
    public var knowledgeFolders: [String]?
    public var knowledgeModel: String?
    public var knowledgeAutoContext: Bool?
    public var knowledgeContextChars: Int?
    public var knowledgeSchedule: String?
    public var knowledgeScheduleHour: Int?
    public var knowledgeScheduleIntervalHours: Int?
    public var knowledgeScheduleAcOnly: Bool?
    public var knowledgeScheduleMinFreeMb: Int?
    public var knowledgeMaxItemsPerRun: Int?
    public init() {}
}

/// One chat in the iMessage / WhatsApp picker.
public struct KnowledgeChat: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var name: String
    public var isGroup: Bool
    public var messages: Int
    public var lastActive: Double
    public var saved: Bool?
}
public struct KnowledgeChatList: Codable, Sendable { public var chats: [KnowledgeChat] }

public struct KnowledgeSourceCheck: Codable, Sendable, Equatable, Identifiable {
    public var source: String; public var label: String; public var ready: Bool; public var message: String
    public var id: String { source + "|" + label }
}
public struct KnowledgeSourceCheckList: Codable, Sendable { public var sources: [KnowledgeSourceCheck] }

/// Pure rules for the chat picker: "*" means every chat; choosing chats one by one replaces it.
public enum ChatSelection {
    public static let all = "*"
    public static func isAll(_ chosen: [String]) -> Bool { chosen.contains(all) }
    public static func toggled(_ chosen: [String], id: String, on: Bool) -> [String] {
        var set = chosen.filter { $0 != all }
        if on { if !set.contains(id) { set.append(id) } } else { set.removeAll { $0 == id } }
        return set
    }
    /// The chosen chats that still exist (a chat deleted on the Mac drops out), in the picker's order.
    public static func pruned(_ chosen: [String], available: [KnowledgeChat]) -> [String] {
        if isAll(chosen) { return [all] }
        let ids = Set(chosen)
        return available.map(\.id).filter { ids.contains($0) }
    }
    public static func summary(_ chosen: [String]) -> String {
        if isAll(chosen) { return "All chats" }
        switch chosen.count { case 0: return "No chats chosen"; case 1: return "1 chat"; default: return "\(chosen.count) chats" }
    }
}

/// Folder entries: three named shortcuts or an absolute path.
public enum KnowledgeFolders {
    public static let presets = ["downloads", "desktop", "documents"]
    public static func label(_ entry: String) -> String {
        switch entry { case "downloads": "Downloads"; case "desktop": "Desktop"; case "documents": "Documents"
        default: (entry as NSString).abbreviatingWithTildeInPath }
    }
    public static func adding(_ list: [String], _ entry: String) -> [String] {
        let e = entry.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !e.isEmpty, !list.contains(e), list.count < 20, presets.contains(e) || e.hasPrefix("/") else { return list }
        return list + [e]
    }
}

// MARK: - Scanned PDFs

public struct VisionStatus: Codable, Sendable, Equatable {
    public var mode: String                 // auto | off
    public var model: String?               // the vision model that would read scans, "endpoint|model"
    public var models: [String]
    public var maxPages: Int
    public var offer: String?               // a download id to offer when no vision model is installed
}

public struct OCRResult: Codable, Sendable, Equatable {
    public var name: String
    public var text: String
    public var model: String
    public var pagesTotal: Int
    public var pagesScanned: Int
    public var pagesRead: Int
    public var pagesWithText: Int
    public var skipped: Int
    public var warning: String?
}

/// When a PDF counts as scanned, and how text read from the scan is combined with what the PDF already had.
public enum ScanPlan {
    /// Little or no selectable text per page: a scan (same rule the Crew uses before rendering pages for a vision model).
    public static func isScanned(chars: Int, pages: Int) -> Bool { pages > 0 && chars / max(pages, 1) < 150 }

    /// OCR text is added after the PDF's own text (a mixed PDF keeps both); each block already says which page it came from.
    public static func merge(original: String, ocr: String) -> String {
        let a = original.trimmingCharacters(in: .whitespacesAndNewlines), b = ocr.trimmingCharacters(in: .whitespacesAndNewlines)
        if b.isEmpty { return a }
        return a.isEmpty ? b : a + "\n\n" + b
    }

    /// The text recognised on a page is good enough to skip the (slower) vision model.
    public static func goodEnough(pagesRead: Int, pagesTried: Int, chars: Int) -> Bool {
        pagesTried > 0 && pagesRead * 2 >= pagesTried && chars >= 40 * pagesRead
    }
}

// MARK: - Routines (reminders and the daily brief)

public struct RoutineSchedule: Codable, Sendable, Equatable {
    public var type: String                 // once | daily | weekdays | weekly | interval
    public var at: String                   // "HH:MM", local
    public var date: String                 // once: "YYYY-MM-DD"
    public var days: [Int]                  // weekly: 0 = Monday … 6 = Sunday
    public var everyMinutes: Int
    public init(type: String = "daily", at: String = "08:00", date: String = "", days: [Int] = [], everyMinutes: Int = 60) {
        self.type = type; self.at = at; self.date = date; self.days = days; self.everyMinutes = everyMinutes
    }
    public static let weekdayNames = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    /// "Every day at 08:00", "Mon, Wed at 07:30", "Every 30 minutes", "On 2026-12-01 at 09:00".
    public var summary: String {
        switch type {
        case "once": return "On \(date) at \(at)"
        case "daily": return "Every day at \(at)"
        case "weekdays": return "Weekdays at \(at)"
        case "weekly": return days.sorted().map { Self.weekdayNames[max(0, min(6, $0))] }.joined(separator: ", ") + " at \(at)"
        case "interval": return everyMinutes % 60 == 0 ? "Every \(everyMinutes / 60) hour\(everyMinutes == 60 ? "" : "s")" : "Every \(everyMinutes) minutes"
        default: return type
        }
    }
}

public struct RoutineItem: Codable, Sendable, Equatable, Identifiable {
    public var id: String
    public var kind: String                 // reminder | brief
    public var title: String
    public var message: String
    public var schedule: RoutineSchedule
    public var enabled: Bool
    public var acOnly: Bool
    public var minFreeMb: Int
    public var model: String
    public var created: Double
    public var lastRun: Double?
    public var lastOutcome: String
    public var nextRun: Double?
    public var deliver: [String]?           // also send to: "whatsapp", "email" (older bridges leave it out)
    public var place: String?               // morning brief: the town or city for the weather
    public var sections: [String]?          // morning brief: calendar, reminders, mail, weather ([] = all)
    public var mailFocus: [String]?         // morning brief: senders or words shown first (nil = the bridge's defaults)
    public var mailSkip: [String]?          // morning brief: senders or words left out (nil = the bridge's defaults)
    public var aiSummary: Bool?             // morning brief: a local model sums up the kept mail (nil = on)
    public var appleMail: Bool?             // morning brief: also unread mail from Apple Mail's accounts (school Exchange)

    public var outcomeText: String? {
        switch lastOutcome {
        case "": return nil
        case "notified": return "Last shown"
        case "low_memory": return "Skipped: not enough free memory"
        case "on_battery": return "Skipped: on battery"
        case "no_model": return "Skipped: no local model was available"
        case "error": return "The model failed"
        default: return lastOutcome
        }
    }
}

/// What is sent to create or edit a routine.
public struct RoutineDraft: Codable, Sendable, Equatable {
    public var kind: String
    public var title: String
    public var message: String
    public var schedule: RoutineSchedule
    public var enabled: Bool
    public var acOnly: Bool
    public var minFreeMb: Int
    public var model: String
    public var deliver: [String]?
    public var place: String?
    public var sections: [String]?
    public var mailFocus: [String]?
    public var mailSkip: [String]?
    public var appleMail: Bool?
    public var aiSummary: Bool?
    public static let defaultMailFocus = ["nytimes.com", "new york times"]
    public static let defaultMailSkip = ["linkedin.com", "facebookmail.com", "quora.com"]
    public static let morningSections = ["calendar", "reminders", "mail", "weather"]
    public init(kind: String = "reminder", title: String = "", message: String = "", schedule: RoutineSchedule = RoutineSchedule(),
                enabled: Bool = true, acOnly: Bool = false, minFreeMb: Int = 2000, model: String = "",
                deliver: [String]? = nil, place: String? = nil, sections: [String]? = nil) {
        self.kind = kind; self.title = title; self.message = message; self.schedule = schedule
        self.enabled = enabled; self.acOnly = acOnly; self.minFreeMb = minFreeMb; self.model = model
        self.deliver = deliver; self.place = place; self.sections = sections
    }
    func with(_ f: (inout RoutineDraft) -> Void) -> RoutineDraft { var d = self; f(&d); return d }
    public init(_ r: RoutineItem) {
        self.init(kind: r.kind, title: r.title, message: r.message, schedule: r.schedule, enabled: r.enabled, acOnly: r.acOnly, minFreeMb: r.minFreeMb, model: r.model,
                  deliver: r.deliver, place: r.place, sections: r.sections)
        self.mailFocus = r.mailFocus; self.mailSkip = r.mailSkip; self.appleMail = r.appleMail; self.aiSummary = r.aiSummary
    }
    /// The morning brief: calendar, reminders, unread mail and weather, emailed to your own address on weekday mornings.
    public static func morning() -> RoutineDraft {
        RoutineDraft(kind: "morning", title: "Morning brief", schedule: RoutineSchedule(type: "weekdays", at: "07:00"),
                     deliver: ["email"], place: "", sections: morningSections)
            .with { $0.mailFocus = defaultMailFocus; $0.mailSkip = defaultMailSkip; $0.appleMail = true }
    }
    /// Problems the editor shows before saving (the bridge checks the same rules again).
    public var problems: [String] {
        var out: [String] = []
        if title.trimmingCharacters(in: .whitespaces).isEmpty { out.append("Give it a title.") }
        if schedule.at.range(of: #"^([01]\d|2[0-3]):[0-5]\d$"#, options: .regularExpression) == nil { out.append("The time must look like 08:30.") }
        if schedule.type == "weekly" && schedule.days.isEmpty { out.append("Choose at least one day.") }
        if schedule.type == "once" && schedule.date.range(of: #"^\d{4}-\d{2}-\d{2}$"#, options: .regularExpression) == nil { out.append("Choose a date.") }
        if schedule.type == "interval" && !(5...10080).contains(schedule.everyMinutes) { out.append("The interval must be between 5 minutes and 7 days.") }
        if kind == "morning" && sections?.isEmpty == true { out.append("Choose at least one thing to include.") }
        return out
    }
}

public struct RoutineList: Codable, Sendable, Equatable { public var routines: [RoutineItem]; public var paused: Bool; public var lastTick: Double? }

public struct RoutineNotification: Codable, Sendable, Equatable, Identifiable {
    public var id: String; public var routineId: String?; public var title: String; public var body: String
    public var created: Double; public var delivered: Bool; public var kind: String
}
public struct RoutineNotificationList: Codable, Sendable { public var notifications: [RoutineNotification] }
public struct RoutineRunResult: Codable, Sendable { public var outcome: String; public var notification: RoutineNotification? }

// MARK: - Context window

public struct ContextInfo: Codable, Sendable, Equatable {
    public struct Plan: Codable, Sendable, Equatable { public var window: Int?; public var chars: [String: Int]; public var reduced: [String: [Int]] }
    public var model: String
    public var contextLength: Int?          // what the model itself supports (nil = the engine doesn't say)
    public var cap: Int                     // Settings: most window asked for
    public var window: Int?                 // what this model really gets
    public var numCtx: Int?
    public var roomChars: Int?              // characters of files, page and notes that fit next to the instructions and the answer
    public var allSources: Plan

    /// One line for the budget settings.
    public func summary(modelName: String) -> String {
        guard let w = window else { return "\(modelName): the server doesn't report its context window, so your settings are used as they are." }
        let native = contextLength.map { $0 > w ? " (the model supports \($0.formatted()); the limit below keeps memory use down)" : "" } ?? ""
        let room = roomChars.map { " About \($0.formatted()) characters of files, page and notes fit in one answer; larger settings are reduced automatically." } ?? ""
        return "\(modelName): \(w.formatted())-token window\(native).\(room)"
    }
}

// MARK: - Voice

public struct VoiceEngineInfo: Codable, Sendable, Equatable, Identifiable {
    public var id: String                   // whisper | parakeet | apple | piper
    public var title: String
    public var ready: Bool
    public var via: String?                 // whisper.cpp | sherpa-onnx | macOS
    public var offer: [String]              // download ids that would make it ready, in order
    public var whisperCpp: String?
    public var fullModel: Bool?             // Kokoro: the faster full-precision model is the one in use
    public var faster: [String]?            // Kokoro: the download that would make it faster
}
public struct WhisperSizeInfo: Codable, Sendable, Equatable, Identifiable {
    public var id: String                   // base.en | small.en | medium.en | large-v3-turbo | large-v3
    public var installed: Bool
    public var download: String             // the download id that installs it
}
/// One Kokoro voice (all 54 come in one package; `picked` = shown in the user's voice menu).
public struct KokoroVoiceInfo: Codable, Sendable, Equatable, Identifiable {
    public var id: String                   // af_heart, bm_george, …
    public var sid: Int
    public var name: String
    public var language: String
    public var gender: String
    public var recommended: Bool
    public var picked: Bool
    public var blend: String?               // a mixed voice (e.g. "Fable 60% + Lewis 40%"); nil for Kokoro's own voices
}
public struct VoiceSide: Codable, Sendable, Equatable {
    public var setting: String              // auto | whisper | parakeet | apple   /  auto | kokoro | piper | apple
    public var active: String               // what is really used now
    public var engines: [VoiceEngineInfo]
    public var speakReplies: Bool?
    public var whisperModel: String?        // speech to text only: the chosen Whisper size for whisper.cpp
    public var whisperModelInUse: String?   // the size really used (the chosen one once downloaded)
    public var whisperModels: [WhisperSizeInfo]?
    public var kokoroVoice: String?         // voice output only: the Kokoro voice used for replies
    public var kokoroVoices: [KokoroVoiceInfo]?
    public var speed: Double?               // voice output only: how fast local voices speak (1 = normal)
    public func engine(_ id: String) -> VoiceEngineInfo? { engines.first { $0.id == id } }
}
public struct VoiceStatus: Codable, Sendable, Equatable { public var stt: VoiceSide; public var tts: VoiceSide }
public struct TranscriptResult: Codable, Sendable, Equatable {
    public var text: String; public var engine: String; public var via: String; public var seconds: Double
    public init(text: String, engine: String, via: String, seconds: Double) { self.text = text; self.engine = engine; self.via = via; self.seconds = seconds }
}

/// Pure rules for push-to-talk.
public enum VoicePlan {
    public enum Next: Equatable { case bridge(String), apple, offer([String]) }
    /// What a press of the mic does: use an installed local engine, offer the download once, or use Apple's on-device speech
    /// (only when nothing is installed and the download was declined, or when Apple is the chosen engine).
    public static func onPress(_ s: VoiceStatus?, declinedDownload: Bool) -> Next {
        guard let s else { return .apple }
        if s.stt.setting == "apple" { return .apple }
        if s.stt.active != "apple" { return .bridge(s.stt.active) }
        let wanted = s.stt.engine(s.stt.setting == "parakeet" ? "parakeet" : "whisper")
        if !declinedDownload, let offer = wanted?.offer, !offer.isEmpty { return .offer(offer) }
        return .apple
    }
    /// Markdown -> what is spoken (code blocks and links are not read out character by character).
    public static func speakable(_ md: String) -> String {
        var s = md.replacingOccurrences(of: #"```[\s\S]*?```"#, with: " (code omitted) ", options: .regularExpression)
        s = s.replacingOccurrences(of: #"\[([^\]]+)\]\([^)]*\)"#, with: "$1", options: .regularExpression)
        s = s.replacingOccurrences(of: #"(?m)^\s{0,3}#{1,6}\s*"#, with: "", options: .regularExpression)
        s = s.replacingOccurrences(of: #"[`*_~>|]"#, with: " ", options: .regularExpression)
        s = s.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
        return s.trimmingCharacters(in: .whitespacesAndNewlines)
    }
    /// For a reply that is still arriving: the next stretch of `raw` (from character `offset`) that ends at a finished sentence,
    /// and where it ends. The first piece is one sentence so the voice starts early; later ones take every finished sentence so far.
    /// Nothing inside an unclosed code block. With `final`, whatever is left. Returns nil when nothing is ready yet.
    public static func readyPiece(_ raw: String, from offset: Int, final: Bool) -> (text: String, end: Int)? {
        let chars = Array(raw)
        guard offset < chars.count else { return nil }
        if final { return (String(chars[offset...]), chars.count) }
        var fences = 0, i = 0, cut: Int? = nil
        while i < chars.count - 1 {
            if chars[i] == "`" && i + 2 < chars.count && chars[i + 1] == "`" && chars[i + 2] == "`" { fences += 1; i += 3; continue }
            if i >= offset, fences % 2 == 0, chars[i] == "\n" || (".!?".contains(chars[i]) && chars[i + 1].isWhitespace) {
                let len = i + 1 - offset
                if len >= 12 || chars[i] == "\n" { cut = i + 1; if offset == 0 { break } }       // the first piece: one sentence is enough
            }
            i += 1
        }
        guard let end = cut else { return nil }
        return (String(chars[offset..<end]), end)
    }
    /// Spoken text in pieces: the first sentence alone (so the voice starts quickly), then sentences grouped up to about `size` characters.
    /// While one piece plays, the next one is being made.
    public static func chunks(_ text: String, size: Int = 320) -> [String] {
        var sentences: [String] = [], cur = ""
        for ch in text {
            cur.append(ch)
            if ".!?;:…".contains(ch) || ch == "\n" { sentences.append(cur); cur = "" }
        }
        if !cur.isEmpty { sentences.append(cur) }
        var out: [String] = [], group = ""
        for s in sentences.map({ $0.trimmingCharacters(in: .whitespaces) }) where !s.isEmpty {
            if out.isEmpty && group.isEmpty { out.append(s); continue }
            if !group.isEmpty && group.count + s.count + 1 > size { out.append(group); group = "" }
            group += group.isEmpty ? s : " " + s
        }
        if !group.isEmpty { out.append(group) }
        // fold tiny fragments ("Hi." "3.") into the next piece so the voice doesn't stutter
        var merged: [String] = []
        for p in out { if let last = merged.last, last.count < 12, merged.count > 0 { merged[merged.count - 1] = last + " " + p } else { merged.append(p) } }
        return merged
    }
}
