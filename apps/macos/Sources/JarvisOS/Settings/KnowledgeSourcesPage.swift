import SwiftUI
import AppKit
import JarvisCore

/// Settings → Knowledge sources: consent, the local model, which chats / notes / folders are read, and when.
/// Everything here was only settable through PUT /settings before (docs/knowledge-mapping.md).
struct KnowledgeSourcesPage: View {
    @Environment(AppModel.self) private var model
    @State private var cfg: KnowledgeSettings?
    @State private var checks: [KnowledgeSourceCheck] = []
    @State private var checking = false
    @State private var error: String?
    @State private var picker: ChatPickerKind?

    var body: some View {
        SettingsPageScaffold(.knowledgeSources) {
            if let e = error { SettingStatus(text: e, kind: .warning) }
            if let c = cfg { content(c) } else { ProgressView().controlSize(.small) }
        }
        .task { await load() }
        .sheet(item: $picker) { kind in ChatPickerSheet(kind: kind, chosen: kind == .imessage ? (cfg?.knowledgeImessageChats ?? []) : (cfg?.knowledgeWhatsappChats ?? [])) { ids in
            Task { var p = KnowledgeSettingsPatch(); if kind == .imessage { p.knowledgeImessageChats = ids } else { p.knowledgeWhatsappChats = ids }; await save(p) }
        } }
    }

    @ViewBuilder private func content(_ c: KnowledgeSettings) -> some View {
        SettingsGroup("Knowledge base", footer: "A local model on this Mac writes short summaries of what you choose below and keeps them as Markdown in \(c.knowledgePath.isEmpty ? "~/ArjunOS Knowledge Base" : (c.knowledgePath as NSString).abbreviatingWithTildeInPath). Your messages, notes and files are never changed. Sensitive items are left out.") {
            SettingToggleRow(title: "Build my knowledge base", isOn: bind(c.knowledgeEnabled) { $0.knowledgeEnabled = $1 })
            SettingToggleRow(title: "I agree to local summaries", subtitle: "Only a model running on this Mac reads the items. Nothing is sent anywhere.",
                             isOn: bind(c.knowledgeConsented) { $0.knowledgeConsented = $1 })
            SettingRow("Model for summaries", subtitle: c.knowledgeModel.isEmpty ? "Choose a local chat model." : nil) {
                DropdownPicker(options: [SettingOption(value: "", title: "Choose…")] + localModels.map { SettingOption(value: $0.key, title: $0.title, subtitle: $0.subtitle) },
                               selection: bind(c.knowledgeModel) { $0.knowledgeModel = $1 }, minWidth: 200)
            }
            SettingRow("Folder", subtitle: "Where the Markdown notes are kept.") {
                HStack(spacing: 8) {
                    if !c.knowledgePath.isEmpty { Button("Default") { Task { var p = KnowledgeSettingsPatch(); p.knowledgePath = ""; await save(p) } }.buttonStyle(GlassButtonStyle()) }
                    Button("Choose…") { chooseFolder { path in var p = KnowledgeSettingsPatch(); p.knowledgePath = path; return p } }.buttonStyle(GlassButtonStyle())
                }
            }
        }
        Group {
            SettingsGroup("Messages", footer: "Messages and WhatsApp need Full Disk Access for ArjunOS (System Settings → Privacy & Security). Nothing is read until you choose chats.") {
                SettingToggleRow(title: "iMessage", subtitle: ChatSelection.summary(c.knowledgeImessageChats), isOn: bind(c.knowledgeImessage) { $0.knowledgeImessage = $1 })
                if c.knowledgeImessage { SettingRow("Chats to read") { Button("Choose chats…") { picker = .imessage }.buttonStyle(GlassButtonStyle()) } }
                SettingToggleRow(title: "WhatsApp", subtitle: ChatSelection.summary(c.knowledgeWhatsappChats), isOn: bind(c.knowledgeWhatsapp) { $0.knowledgeWhatsapp = $1 })
                if c.knowledgeWhatsapp { SettingRow("Chats to read") { Button("Choose chats…") { picker = .whatsapp }.buttonStyle(GlassButtonStyle()) } }
                SettingRow("How far back", subtitle: "Messages older than this are not read.") {
                    DropdownPicker(options: [30, 90, 180, 365, 730].map { SettingOption(value: $0, title: $0 < 365 ? "\($0) days" : "\($0 / 365) year\($0 >= 730 ? "s" : "")") }
                                   + ([30, 90, 180, 365, 730].contains(c.knowledgeImessageDays) ? [] : [SettingOption(value: c.knowledgeImessageDays, title: "\(c.knowledgeImessageDays) days")]),
                                   selection: bind(c.knowledgeImessageDays) { $0.knowledgeImessageDays = $1 })
                }
                SettingRow("Full Disk Access") { Button("Open Privacy Settings") { openFullDiskAccess() }.buttonStyle(GlassButtonStyle()) }
            }
            SettingsGroup("Notes and documents", footer: "Locked and deleted Apple Notes are never read. Folders are read for documents (PDF, Word, text); images are skipped.") {
                SettingToggleRow(title: "Apple Notes", subtitle: "Needs Full Disk Access.", isOn: bind(c.knowledgeNotes) { $0.knowledgeNotes = $1 })
                SettingToggleRow(title: "Photos", subtitle: "One note per day of photos. Your knowledge model describes them if it can see pictures; otherwise Apple's on-device recognition is used. Screenshots are skipped.",
                                 isOn: bind(c.knowledgePhotos ?? false) { $0.knowledgePhotos = $1 })
                if c.knowledgePhotos == true {
                    SettingRow("Photos from the last") {
                        DropdownPicker(options: [90, 180, 365, 730].map { SettingOption(value: $0, title: $0 < 365 ? "\($0) days" : "\($0 / 365) year\($0 >= 730 ? "s" : "")") }
                                       + ([90, 180, 365, 730].contains(c.knowledgePhotosDays ?? 730) ? [] : [SettingOption(value: c.knowledgePhotosDays ?? 730, title: "\(c.knowledgePhotosDays ?? 730) days")]),
                                       selection: bind(c.knowledgePhotosDays ?? 730) { $0.knowledgePhotosDays = $1 })
                    }
                }
                ForEach(KnowledgeFolders.presets, id: \.self) { f in
                    SettingToggleRow(title: KnowledgeFolders.label(f), isOn: Binding(get: { c.knowledgeFolders.contains(f) }, set: { on in
                        Task { var p = KnowledgeSettingsPatch(); p.knowledgeFolders = on ? KnowledgeFolders.adding(c.knowledgeFolders, f) : c.knowledgeFolders.filter { $0 != f }; await save(p) }
                    }))
                }
                ForEach(c.knowledgeFolders.filter { !KnowledgeFolders.presets.contains($0) }, id: \.self) { f in
                    SettingRow(KnowledgeFolders.label(f)) {
                        Button("Remove") { Task { var p = KnowledgeSettingsPatch(); p.knowledgeFolders = c.knowledgeFolders.filter { $0 != f }; await save(p) } }.buttonStyle(GlassButtonStyle())
                    }
                }
                SettingRow("Another folder") {
                    Button("Add folder…") { chooseFolder { path in var p = KnowledgeSettingsPatch(); p.knowledgeFolders = KnowledgeFolders.adding(c.knowledgeFolders, path); return p } }
                        .buttonStyle(GlassButtonStyle()).disabled(c.knowledgeFolders.count >= 20)
                }
            }
            SettingsGroup("Schedule", footer: "A schedule only continues an analysis you started with Run in Knowledge → Personal. It never overrides Pause, and it skips a run rather than slow down your Mac.") {
                SettingRow("When") {
                    DropdownPicker(options: [SettingOption(value: "off", title: "Only when I press Run"),
                                             SettingOption(value: "nightly", title: "Nightly", subtitle: "Starts at the hour below"),
                                             SettingOption(value: "interval", title: "Every few hours", subtitle: "At the interval below")],
                                   selection: bind(c.knowledgeSchedule) { $0.knowledgeSchedule = $1 }, minWidth: 190)
                }
                if c.knowledgeSchedule == "nightly" {
                    SettingRow("Start hour") { NumberStepper(value: bind(c.knowledgeScheduleHour) { $0.knowledgeScheduleHour = $1 }, range: 0...23) }
                }
                if c.knowledgeSchedule == "interval" {
                    SettingRow("Hours between runs") { NumberStepper(value: bind(c.knowledgeScheduleIntervalHours) { $0.knowledgeScheduleIntervalHours = $1 }, range: 1...168) }
                }
                SettingToggleRow(title: "Only on power", subtitle: "Skip scheduled runs on battery.", isOn: bind(c.knowledgeScheduleAcOnly) { $0.knowledgeScheduleAcOnly = $1 })
                SettingRow("Keep this much memory free", subtitle: "Skip a run when less is free, so it never competes with your own models.") {
                    DropdownPicker(options: [1000, 2000, 3000, 4000, 6000, 8000].map { SettingOption(value: $0, title: "\($0 / 1000) GB") }
                                   + ([1000, 2000, 3000, 4000, 6000, 8000].contains(c.knowledgeScheduleMinFreeMb) ? [] : [SettingOption(value: c.knowledgeScheduleMinFreeMb, title: "\(c.knowledgeScheduleMinFreeMb) MB")]),
                                   selection: bind(c.knowledgeScheduleMinFreeMb) { $0.knowledgeScheduleMinFreeMb = $1 })
                }
                SettingRow("Items per run", subtitle: "The next run continues where this one stopped.") {
                    NumberStepper(value: bind(c.knowledgeMaxItemsPerRun) { $0.knowledgeMaxItemsPerRun = $1 }, range: 10...1000, step: 10)
                }
            }
            SettingsGroup("In chat") {
                SettingToggleRow(title: "Give the model matching notes", subtitle: "Knowledge-base notes that match your question are added to the conversation.",
                                 isOn: bind(c.knowledgeAutoContext) { $0.knowledgeAutoContext = $1 })
                SettingRow("How much") {
                    DropdownPicker(options: characterOptions([(1500, "Little"), (3000, "Standard"), (6000, "More"), (12000, "A lot")], current: c.knowledgeContextChars),
                                   selection: bind(c.knowledgeContextChars) { $0.knowledgeContextChars = $1 })
                }
                ContextWindowNote()
            }
            SettingsGroup("Check") {
                SettingRow("Can \(AppName.current) read the sources you chose?") {
                    HStack { if checking { ProgressView().controlSize(.small) }
                        Button("Check sources") { Task { await check() } }.buttonStyle(GlassButtonStyle()).disabled(checking) }
                }
                ForEach(checks) { ch in SettingBlock { SettingStatus(text: "\(ch.label): \(ch.message)", kind: ch.ready ? .good : .warning) } }
            }
        }
        .disabled(!c.knowledgeEnabled)
    }

    // MARK: helpers

    private var localModels: [(key: String, title: String, subtitle: String?)] {
        model.chatModels.filter { $0.local != false }.compactMap { m in
            guard let id = m.modelID else { return nil }
            return ("\(m.endpoint)|\(id)", AppModel.shortModelName(id), m.contextLength.map { "\($0.formatted()) token window" })
        }
    }

    private func bind<V>(_ value: V, _ set: @escaping (inout KnowledgeSettingsPatch, V) -> Void) -> Binding<V> {
        Binding(get: { value }, set: { v in Task { var p = KnowledgeSettingsPatch(); set(&p, v); await save(p) } })
    }

    private func load() async {
        guard let c = model.bridge else { return }
        do { cfg = try await c.knowledgeSettings(); error = nil } catch { self.error = error.localizedDescription }
    }
    private func save(_ p: KnowledgeSettingsPatch) async {
        guard let c = model.bridge else { return }
        do { cfg = try await c.updateKnowledgeSettings(p); error = nil; await model.refreshSettings() }
        catch { self.error = error.localizedDescription }
    }
    private func check() async {
        guard let c = model.bridge else { return }
        checking = true; defer { checking = false }
        do { checks = try await c.knowledgeSourceCheck() } catch { self.error = error.localizedDescription }
    }
    private func chooseFolder(_ patch: @escaping (String) -> KnowledgeSettingsPatch) {
        let p = NSOpenPanel(); p.canChooseDirectories = true; p.canChooseFiles = false; p.allowsMultipleSelection = false; p.prompt = "Choose"
        if p.runModal() == .OK, let url = p.url { Task { await save(patch(url.path)) } }
    }
    private func openFullDiskAccess() {
        if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles") { NSWorkspace.shared.open(u) }
    }
}

enum ChatPickerKind: String, Identifiable { case imessage, whatsapp; var id: String { rawValue }
    var title: String { self == .imessage ? "iMessage" : "WhatsApp" } }

/// Lists the chats on this Mac (names only; nothing is read until you save) and lets you pick which ones the knowledge base may read.
struct ChatPickerSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let kind: ChatPickerKind
    @State var chosen: [String]
    let onSave: ([String]) -> Void
    @State private var chats: [KnowledgeChat] = []
    @State private var loading = true
    @State private var error: String?
    @State private var query = ""

    init(kind: ChatPickerKind, chosen: [String], onSave: @escaping ([String]) -> Void) {
        self.kind = kind; self._chosen = State(initialValue: chosen); self.onSave = onSave
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Choose \(kind.title) chats").font(.title3.bold())
            Text("Only the chats you tick are read, and only by a model on this Mac.").font(.callout).foregroundStyle(.secondary)
            Toggle("All chats, including new ones", isOn: Binding(get: { ChatSelection.isAll(chosen) }, set: { chosen = $0 ? [ChatSelection.all] : [] }))
            TextField("Search chats", text: $query).textFieldStyle(.roundedBorder).disabled(ChatSelection.isAll(chosen))
            Group {
                if loading { ProgressView().frame(maxWidth: .infinity, minHeight: 200) }
                else if let error { SettingStatus(text: error, kind: .warning).frame(maxWidth: .infinity, minHeight: 120, alignment: .topLeading) }
                else {
                    List(filtered) { c in
                        Toggle(isOn: Binding(get: { ChatSelection.isAll(chosen) || chosen.contains(c.id) }, set: { chosen = ChatSelection.toggled(chosen, id: c.id, on: $0) })) {
                            VStack(alignment: .leading, spacing: 1) {
                                Text(c.name.isEmpty ? "Unnamed chat" : c.name).lineLimit(1)
                                Text("\(c.isGroup ? "Group · " : "")\(c.messages) messages · last \(Date(timeIntervalSince1970: c.lastActive).formatted(date: .abbreviated, time: .omitted))")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        .disabled(ChatSelection.isAll(chosen))
                    }
                    .frame(minHeight: 280)
                }
            }
            HStack {
                Text(ChatSelection.summary(chosen)).font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(GlassButtonStyle())
                Button("Save") { onSave(ChatSelection.isAll(chosen) ? chosen : ChatSelection.pruned(chosen, available: chats)); dismiss() }
                    .keyboardShortcut(.defaultAction).buttonStyle(GlassButtonStyle(prominent: true)).disabled(loading && error == nil)
            }
        }
        .padding(22).frame(width: 520, height: 560)
        .task { await load() }
    }

    private var filtered: [KnowledgeChat] {
        let q = query.trimmingCharacters(in: .whitespaces).lowercased()
        return q.isEmpty ? chats : chats.filter { $0.name.lowercased().contains(q) }
    }
    private func load() async {
        guard let c = model.bridge else { loading = false; error = "The local bridge isn't running."; return }
        defer { loading = false }
        do { chats = try await (kind == .imessage ? c.iMessageChats() : c.whatsAppChats()) }
        catch let BridgeError.http(status, message) where status == 409 {
            error = message + " Give ArjunOS Full Disk Access in System Settings → Privacy & Security, then open this again."
        } catch { self.error = error.localizedDescription }
    }
}
