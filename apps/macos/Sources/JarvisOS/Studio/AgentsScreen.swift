// SPDX-License-Identifier: Apache-2.0
// Specialist agents, Outputs gallery, "Built for you", Marketplace (ideas from Dodaios), Search past chats and Import (from Hermes Agent).
import SwiftUI
import AppKit
import UniformTypeIdentifiers
import JarvisCore

enum AgentsTab: String, CaseIterable, Identifiable {
    case specialists = "Agents", outputs = "Outputs", built = "Built for you", market = "Marketplace", search = "Search chats", importing = "Import"
    var id: String { rawValue }
    var symbol: String {
        switch self { case .specialists: "person.2.crop.square.stack"; case .outputs: "tray.full"; case .built: "wand.and.stars"; case .market: "bag"
        case .search: "magnifyingglass"; case .importing: "square.and.arrow.down.on.square" }
    }
}

struct AgentsScreen: View {
    @SceneStorage("agentsTab") private var tab: AgentsTab = .specialists
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Agents").font(.largeTitle.bold())
                Spacer()
                Picker("", selection: $tab) { ForEach(AgentsTab.allCases) { t in Label(t.rawValue, systemImage: t.symbol).tag(t) } }
                    .pickerStyle(.segmented).labelsHidden().frame(maxWidth: 820)
            }
            .padding(.horizontal, 28)
            Group {
                switch tab {
                case .specialists: SpecialistsTab()
                case .outputs: OutputsTab()
                case .built: BuiltForYouTab()
                case .market: MarketplaceTab()
                case .search: HistorySearchTab()
                case .importing: ImportTab()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .padding(.top, 8)
    }
}

// MARK: - Specialists

private struct SpecialistsTab: View {
    @Environment(AppModel.self) private var model
    @State private var list: SpecialistList?
    @State private var selected: String?
    @State private var editing: Specialist?
    @State private var error: String?

    var body: some View {
        HSplitView {
            VStack(alignment: .leading, spacing: 8) {
                List(selection: $selected) {
                    ForEach(list?.agents ?? []) { a in
                        Label { VStack(alignment: .leading) { Text(a.name); Text(a.description).font(.caption).foregroundStyle(.secondary).lineLimit(1) } }
                        icon: { Image(systemName: a.icon) }.tag(a.id)
                    }
                }
                .scrollContentBackground(.hidden)
                Menu {
                    ForEach(list?.templates ?? []) { t in Button(t.name) { create(template: t.id) } }
                    Divider()
                    Button("Blank agent") { create(template: nil) }
                } label: { Label("New agent", systemImage: "plus") }.menuStyle(.borderlessButton).padding(8)
                if let error { Text(error).font(.caption).foregroundStyle(.red).padding(.horizontal, 8) }
            }
            .frame(minWidth: 220, maxWidth: 300)
            if let id = selected, let a = list?.agents.first(where: { $0.id == id }) {
                SpecialistChat(agent: a, onEdit: { editing = a }, onDeleted: { selected = nil; Task { await refresh() } })
            } else {
                ContentUnavailableView("Pick or create an agent", systemImage: "person.crop.circle.badge.plus",
                                       description: Text("A specialist keeps its own chat, instructions, routines and saved outputs."))
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .padding(.horizontal, 16).padding(.bottom, 12)
        .task { await refresh() }
        .sheet(item: $editing) { a in SpecialistEditor(agent: a) { await refresh() } }
    }
    private func refresh() async {
        do { list = try await model.bridge?.specialists(); error = nil } catch { self.error = error.localizedDescription }
    }
    private func create(template: String?) {
        Task {
            do {
                let a = try await model.bridge?.createSpecialist(.init(name: template == nil ? "New agent" : nil, template: template))
                await refresh(); selected = a?.id; if template == nil { editing = a }
            } catch { self.error = error.localizedDescription }
        }
    }
}

private struct SpecialistChat: View {
    @Environment(AppModel.self) private var model
    let agent: Specialist
    let onEdit: () -> Void
    let onDeleted: () -> Void
    @State private var messages: [StoredMessage] = []
    @State private var outputs: [OutputRow] = []
    @State private var draft = ""
    @State private var streaming = ""
    @State private var busy = false
    @State private var note: String?
    @State private var showRoutine = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Image(systemName: agent.icon).font(.title2)
                VStack(alignment: .leading) { Text(agent.name).font(.title3.bold()); Text(agent.model.isEmpty ? "Automatic model" : ModelRefs.label(agent.model)).font(.caption).foregroundStyle(.secondary) }
                Spacer()
                Button { showRoutine = true } label: { Label("Routine", systemImage: "clock.arrow.circlepath") }.buttonStyle(GlassButtonStyle())
                Button("Edit", action: onEdit).buttonStyle(GlassButtonStyle())
                Menu {
                    Button("Clear chat") { Task { try? await model.bridge?.clearSpecialistChat(agent.id); await load() } }
                    Button("Delete agent", role: .destructive) { Task { try? await model.bridge?.deleteSpecialist(agent.id); onDeleted() } }
                } label: { Image(systemName: "ellipsis.circle") }.menuStyle(.borderlessButton).fixedSize()
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        ForEach(Array(messages.enumerated()), id: \.offset) { i, m in bubble(m.role, m.content, saveable: m.role == "assistant").id(i) }
                        if busy { bubble("assistant", streaming.isEmpty ? "…" : streaming, saveable: false).id(-1) }
                    }.padding(12)
                }
                .onChange(of: messages.count) { _, n in proxy.scrollTo(n - 1, anchor: .bottom) }
            }
            .liquidGlass(in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            if !outputs.isEmpty { Text("\(outputs.count) saved output(s) — see Outputs").font(.caption).foregroundStyle(.secondary) }
            if let note { Text(note).font(.caption).foregroundStyle(.orange) }
            HStack {
                TextField("Message \(agent.name)…", text: $draft, axis: .vertical).lineLimit(1...5).glassField().onSubmit(send)
                Button("Send", action: send).buttonStyle(GlassButtonStyle()).disabled(busy || draft.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .task(id: agent.id) { await load() }
        .sheet(isPresented: $showRoutine) { AgentRoutineSheet(agent: agent) }
    }

    private func bubble(_ role: String, _ text: String, saveable: Bool) -> some View {
        VStack(alignment: role == "user" ? .trailing : .leading, spacing: 4) {
            Text(LocalizedStringKey(text)).textSelection(.enabled).padding(10)
                .background(role == "user" ? Theme.accent.opacity(0.25) : Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 12))
            if saveable {
                Button("Save as output") { Task { _ = try? await model.bridge?.saveSpecialistOutput(agent.id, title: String(text.prefix(60)), text: text); await load() } }
                    .buttonStyle(.link).font(.caption)
            }
        }.frame(maxWidth: .infinity, alignment: role == "user" ? .trailing : .leading)
    }
    private func load() async {
        if let d = try? await model.bridge?.specialist(agent.id) { messages = d.chat.messages; outputs = d.outputs }
    }
    private func send() {
        let t = draft.trimmingCharacters(in: .whitespacesAndNewlines); guard !t.isEmpty, !busy, let c = model.bridge else { return }
        draft = ""; busy = true; streaming = ""; note = nil
        messages.append(StoredMessage(id: nil, role: "user", content: t, model: nil))
        Task {
            do {
                for try await ev in try await c.specialistChat(agent.id, text: t) {
                    if let d = ev.delta { streaming += d }
                    if ev.approval != nil { note = "Waiting for your approval (Tasks screen)." }
                    if let e = ev.error { note = e["message"]?.description ?? "The model failed." }
                }
            } catch { note = error.localizedDescription }
            busy = false; await load()
        }
    }
}


private struct SpecialistEditor: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let agent: Specialist
    let onSaved: () async -> Void
    @State private var name = ""; @State private var desc = ""; @State private var prompt = ""; @State private var replace = false
    @State private var modelRef: String?; @State private var folder = ""; @State private var error: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Edit agent").font(.title2.bold())
            TextField("Name", text: $name).glassField()
            TextField("What it is for", text: $desc).glassField()
            Text("Its own instructions").font(.headline)
            TextEditor(text: $prompt).font(.body).frame(minHeight: 180).padding(4).background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 8))
            Toggle("Replace the main system prompt instead of adding to it", isOn: $replace)
            HStack { Text("Model"); ModelRefPicker(title: "Automatic", selection: $modelRef); if modelRef != nil { Button("Automatic") { modelRef = nil }.buttonStyle(.link) } }
            HStack { TextField("Project folder (optional, for context files)", text: $folder).glassField(); Button("Choose…") { pickFolder { folder = $0 } } }
            if let error { Text(error).foregroundStyle(.red).font(.caption) }
            HStack { Spacer(); Button("Cancel") { dismiss() }; Button("Save") { save() }.buttonStyle(GlassButtonStyle()) }
        }
        .padding(22).frame(width: 600)
        .onAppear { name = agent.name; desc = agent.description; prompt = agent.systemPrompt; replace = agent.promptMode == "replace"
            modelRef = agent.model.isEmpty ? nil : agent.model; folder = agent.projectFolder }
    }
    private func save() {
        Task {
            do {
                _ = try await model.bridge?.updateSpecialist(agent.id, .init(name: name, description: desc, systemPrompt: prompt, promptMode: replace ? "replace" : "append",
                                                                            model: modelRef ?? "", projectFolder: folder))
                await onSaved(); dismiss()
            } catch { self.error = error.localizedDescription }
        }
    }
}

/// A routine that runs this agent on a schedule; the result is saved in Outputs and can also go to WhatsApp.
private struct AgentRoutineSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let agent: Specialist
    @State private var title = ""; @State private var task = ""; @State private var at = "08:00"; @State private var whatsapp = false; @State private var error: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("New routine for \(agent.name)").font(.title2.bold())
            TextField("Title", text: $title).glassField()
            TextField("What should it do each time?", text: $task, axis: .vertical).lineLimit(2...6).glassField()
            HStack { Text("Every day at"); TextField("08:00", text: $at).glassField().frame(width: 80) }
            Toggle("Also send the result to WhatsApp (when connected)", isOn: $whatsapp)
            Text("Scheduled runs use a local model or your own subscription, without tools that need approval.").font(.caption).foregroundStyle(.secondary)
            if let error { Text(error).foregroundStyle(.red).font(.caption) }
            HStack { Spacer(); Button("Cancel") { dismiss() }; Button("Create") { create() }.buttonStyle(GlassButtonStyle()).disabled(title.isEmpty || task.isEmpty) }
        }.padding(22).frame(width: 520)
    }
    private struct Body_: Encodable { var kind = "agent"; var title: String; var message: String; var agentId: String; var deliver: [String]; var schedule: [String: String] }
    private struct Made: Decodable { var id: String }
    private func create() {
        Task {
            do {
                let b = Body_(title: title, message: task, agentId: agent.id, deliver: whatsapp ? ["whatsapp"] : [], schedule: ["type": "daily", "at": at])
                let _: Made = try await model.bridge!.send("POST", "/v1/routines", body: b)
                dismiss()
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Outputs gallery

private struct OutputsTab: View {
    @Environment(AppModel.self) private var model
    @State private var rows: [OutputRow] = []
    @State private var kind = ""
    @State private var q = ""
    @State private var open: (title: String, text: String)?
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Picker("", selection: $kind) {
                    Text("Everything").tag(""); Text("Agents").tag("agent"); Text("Routines").tag("routine"); Text("Crew reports").tag("crew")
                    Text("Research").tag("research"); Text("Documents").tag("document"); Text("Notes").tag("note"); Text("Files").tag("file")
                }.labelsHidden().frame(width: 180)
                TextField("Filter by title", text: $q).glassField().frame(width: 240)
                Spacer()
                Button { Task { await load() } } label: { Image(systemName: "arrow.clockwise") }.buttonStyle(.borderless)
            }
            ScrollView {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 240), spacing: 10)], spacing: 10) {
                    ForEach(rows) { r in
                        WorkspaceCard {
                            VStack(alignment: .leading, spacing: 6) {
                                Label(r.kind.capitalized, systemImage: symbol(r.kind)).font(.caption).foregroundStyle(.secondary)
                                Text(r.title).font(.headline).lineLimit(2)
                                if let c = r.created { Text(Date(timeIntervalSince1970: c).formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(.tertiary) }
                            }
                        }
                        .onTapGesture { show(r) }
                    }
                }
            }
            if rows.isEmpty { Text("Nothing yet. Specialist results, routine results, crew reports, research, documents, notes and files the assistant created show up here.").foregroundStyle(.secondary) }
        }
        .padding(.horizontal, 28)
        .task(id: kind + q) { await load() }
        .sheet(isPresented: Binding(get: { open != nil }, set: { if !$0 { open = nil } })) {
            VStack(alignment: .leading) {
                Text(open?.title ?? "").font(.title3.bold())
                ScrollView { Text(LocalizedStringKey(open?.text ?? "")).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                HStack { Button("Copy") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(open?.text ?? "", forType: .string) }; Spacer(); Button("Close") { open = nil } }
            }.padding(20).frame(width: 700, height: 560)
        }
    }
    private func symbol(_ k: String) -> String {
        switch k { case "agent": "person.crop.square"; case "routine": "clock"; case "crew": "person.3"; case "research": "doc.text.magnifyingglass"
        case "document": "doc.richtext"; case "note": "note.text"; default: "doc" }
    }
    private func load() async { rows = (try? await model.bridge?.outputs(kind: kind, q: q)) ?? [] }
    private func show(_ r: OutputRow) {
        Task {
            switch r.where {
            case "studio": if let t = try? await model.bridge?.outputText(r.id) { open = (r.title, t) }
            case "file": if let t = try? await model.bridge?.outputFileText(r.id) { open = (r.title, t) }
            default: open = (r.title, "Open it in Workspace → \(r.where?.capitalized ?? "").");
            }
        }
    }
}

// MARK: - Built for you

private struct BuiltForYouTab: View {
    @Environment(AppModel.self) private var model
    @State private var list: ProposalList?
    @State private var error: String?
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Text("\(AppName.current) looks at your own messages on this Mac for things you ask again and again, and suggests a skill, a daily routine or a specialist agent. Nothing is built until you accept, and you can undo anything it built.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                HStack {
                    Toggle("Look for repeated requests", isOn: Binding(get: { list?.settings.enabled ?? true }, set: { v in Task { try? await model.bridge?.setProposalsEnabled(v); await load() } }))
                    Spacer()
                    Button("Check now") { Task { _ = try? await model.bridge?.scanProposals(); await load() } }.buttonStyle(GlassButtonStyle())
                }
                ForEach(list?.proposals ?? []) { p in
                    WorkspaceCard {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack { Text(p.title).font(.headline); Spacer(); Text(p.state.capitalized).font(.caption).foregroundStyle(.secondary) }
                            Text(p.reason).font(.callout)
                            ForEach(p.examples, id: \.self) { e in Text("“\(e)”").font(.caption).foregroundStyle(.secondary).lineLimit(2) }
                            if let a = p.artefact { Text("Built: \(a.kind) \(a.ref)").font(.caption.monospaced()).foregroundStyle(.secondary) }
                            HStack {
                                if p.state == "proposed" {
                                    Button("Build it") { act(p, "accept") }.buttonStyle(GlassButtonStyle())
                                    Button("No thanks") { act(p, "decline") }.buttonStyle(.link)
                                } else if p.state == "built" {
                                    Button("Undo") { act(p, "revert") }.buttonStyle(GlassButtonStyle())
                                }
                            }
                        }
                    }
                }
                if list?.proposals.isEmpty ?? false { Text("No suggestions yet.").foregroundStyle(.secondary) }
                if let error { SettingStatus(text: error, kind: .bad) }
            }
            .padding(.horizontal, 28).padding(.bottom, 24).frame(maxWidth: 820, alignment: .leading)
        }
        .task { await load() }
    }
    private func load() async { list = try? await model.bridge?.proposals() }
    private func act(_ p: Proposal, _ a: String) {
        Task { do { _ = try await model.bridge?.actOnProposal(p.id, a); error = nil; await load() } catch { self.error = error.localizedDescription } }
    }
}

// MARK: - Marketplace

private struct MarketplaceTab: View {
    @Environment(AppModel.self) private var model
    @State private var settings: MarketSettings?
    @State private var catalog: MarketCatalog?
    @State private var installs: [MarketInstall] = []
    @State private var preview: MarketPreview?
    @State private var git = ""
    @State private var error: String?
    @State private var busy = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                SettingsGroup("Community catalog", footer: "Off until you allow it. Only the catalog list is downloaded; each install is shown in full and needs your approval. Skills arrive as drafts and MCP servers need their own approval before they run.") {
                    SettingToggleRow(title: "Allow the community catalog", subtitle: settings?.catalogUrl,
                                     isOn: Binding(get: { settings?.catalogAllowed ?? false }, set: { v in Task { settings = try? await model.bridge?.setMarketAllowed(v); await load(refresh: v) } }))
                        .disabled(settings?.offline ?? false)
                }
                HStack {
                    TextField("Install from a Git address (https://…)", text: $git).glassField()
                    Button("Preview") { previewGit() }.buttonStyle(GlassButtonStyle()).disabled(!git.hasPrefix("https://") || busy)
                    Button("From a folder…") { pickFolder { f in Task { await run { try await model.bridge?.marketPreview(folder: f) } } } }.buttonStyle(GlassButtonStyle())
                }
                if let error { SettingStatus(text: error, kind: .bad) }
                if let note = catalog?.note { SettingStatus(text: note, kind: .info) }
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 260), spacing: 10)], spacing: 10) {
                    ForEach(catalog?.items ?? []) { it in
                        WorkspaceCard {
                            VStack(alignment: .leading, spacing: 6) {
                                Label(it.kind.capitalized, systemImage: it.kind == "skill" ? "wand.and.rays" : it.kind == "agent" ? "person.crop.square" : "puzzlepiece.extension").font(.caption).foregroundStyle(.secondary)
                                Text(it.title).font(.headline)
                                Text(it.description ?? "").font(.caption).foregroundStyle(.secondary).lineLimit(3)
                                HStack {
                                    if let p = it.publisher { Text("by \(p)").font(.caption2).foregroundStyle(.tertiary) }
                                    Spacer()
                                    Button(it.installed == true ? "Installed" : "Review…") { Task { await run { try await model.bridge?.marketPreview(key: it.key) } } }
                                        .buttonStyle(GlassButtonStyle()).disabled(it.installed == true)
                                }
                            }
                        }
                    }
                }
                if !installs.isEmpty {
                    SettingsGroup("Installed") {
                        ForEach(installs.filter { $0.removed == nil }) { i in
                            SettingRow(i.title, subtitle: i.kind) { Button("Uninstall") { Task { try? await model.bridge?.marketUninstall(i.id); await load(refresh: false) } }.buttonStyle(GlassButtonStyle()) }
                        }
                    }
                }
            }
            .padding(.horizontal, 28).padding(.bottom, 24).frame(maxWidth: 900, alignment: .leading)
        }
        .task { settings = try? await model.bridge?.marketSettings(); await load(refresh: false) }
        .sheet(item: Binding(get: { preview.map { PreviewBox(p: $0) } }, set: { if $0 == nil { preview = nil } })) { box in
            InstallReviewSheet(preview: box.p) { await load(refresh: false) }
        }
    }
    struct PreviewBox: Identifiable { let p: MarketPreview; var id: String { p.previewId } }
    private func load(refresh: Bool) async {
        catalog = try? await model.bridge?.marketCatalog(refresh: refresh)
        installs = (try? await model.bridge?.marketInstalls()) ?? []
    }
    private func previewGit() { Task { await run { try await model.bridge?.marketPreview(git: git) } } }
    private func run(_ op: () async throws -> MarketPreview?) async {
        busy = true; defer { busy = false }
        do { preview = try await op(); error = nil } catch { self.error = error.localizedDescription }
    }
}

private struct InstallReviewSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let preview: MarketPreview
    let onDone: () async -> Void
    @State private var chosen: Set<String> = []
    @State private var error: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Review before installing").font(.title2.bold())
            Text("This is exactly what will be added. Read it: skills and agent instructions are shown in full.").font(.callout).foregroundStyle(.secondary)
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    ForEach(preview.items) { it in
                        VStack(alignment: .leading, spacing: 6) {
                            Toggle(isOn: Binding(get: { chosen.contains(it.key) }, set: { v in if v { chosen.insert(it.key) } else { chosen.remove(it.key) } })) {
                                Text("\(it.kind.capitalized): \(it.title)").font(.headline)
                            }
                            ForEach(it.willAdd ?? [], id: \.self) { w in Label(w, systemImage: "plus.circle").font(.caption) }
                            ForEach(it.warnings ?? [], id: \.self) { w in Label(w, systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange) }
                            if let c = it.content, !c.isEmpty {
                                ScrollView { Text(c).font(.system(.caption, design: .monospaced)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                                    .frame(maxHeight: 180).padding(6).background(Color.black.opacity(0.3), in: RoundedRectangle(cornerRadius: 8))
                            }
                        }
                    }
                }
            }
            if let error { Text(error).foregroundStyle(.red).font(.caption) }
            HStack { Spacer(); Button("Cancel") { dismiss() }; Button("Install selected") { install() }.buttonStyle(GlassButtonStyle()).disabled(chosen.isEmpty) }
        }
        .padding(22).frame(width: 700, height: 600)
        .onAppear { chosen = Set(preview.items.map(\.key)) }
    }
    private func install() {
        Task {
            do {
                let r = try await model.bridge?.marketInstall(previewId: preview.previewId, keys: Array(chosen))
                if let e = r?.errors.first { error = e["error"] } else { await onDone(); dismiss() }
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Search past conversations (+ trajectory export)

private struct HistorySearchTab: View {
    @Environment(AppModel.self) private var model
    @State private var q = ""
    @State private var result: HistorySearch?
    @State private var summary: String?
    @State private var busy = false
    @State private var error: String?
    @State private var includeSystem = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                TextField("Search all your past conversations", text: $q).glassField().onSubmit { search() }
                Button("Search") { search() }.buttonStyle(GlassButtonStyle()).disabled(q.isEmpty)
                Button("Summarise") { summarise() }.buttonStyle(GlassButtonStyle()).disabled(q.isEmpty || busy)
                    .help("A local model sums up what your past chats said about this")
            }
            if let s = summary { WorkspaceCard { Text(LocalizedStringKey(s)).textSelection(.enabled) } }
            if result?.relaxed == true { Text("No message had every word, so these match any of them.").font(.caption).foregroundStyle(.secondary) }
            if let error { SettingStatus(text: error, kind: .bad) }
            List(result?.hits ?? []) { h in
                VStack(alignment: .leading, spacing: 3) {
                    HStack { Text(h.title).font(.headline); Text(h.source == "chat" ? "" : h.source.capitalized).font(.caption).foregroundStyle(.secondary); Spacer()
                        Text(Date(timeIntervalSince1970: h.timestamp).formatted(date: .abbreviated, time: .omitted)).font(.caption).foregroundStyle(.tertiary) }
                    Text("\(h.role == "user" ? "You" : "Assistant"): \(h.snippet)").font(.callout).foregroundStyle(.secondary).lineLimit(3)
                }
                .contentShape(Rectangle())
                .onTapGesture { if h.source == "chat", let id = UUID(uuidString: h.conversationId), let c = model.conversations.first(where: { $0.id == id }) { model.select(c) } }
            }
            .scrollContentBackground(.hidden)
            HStack {
                Toggle("Include the system prompt", isOn: $includeSystem)
                Spacer()
                Button { export() } label: { Label("Export all chats for fine-tuning (ShareGPT JSONL)…", systemImage: "square.and.arrow.up") }.buttonStyle(GlassButtonStyle())
            }
            .font(.callout)
        }
        .padding(.horizontal, 28).padding(.bottom, 12)
    }
    private func search() { Task { do { result = try await model.bridge?.searchHistory(q); summary = nil; error = nil } catch { self.error = error.localizedDescription } } }
    private func summarise() {
        busy = true
        Task { do { summary = try await model.bridge?.summariseHistory(q).summary; error = nil } catch { self.error = error.localizedDescription }; busy = false }
    }
    private func export() {
        Task {
            do {
                guard let e = try await model.bridge?.exportTrajectories(includeSystemPrompt: includeSystem) else { return }
                let p = NSSavePanel(); p.nameFieldStringValue = "arjunos-conversations.jsonl"; p.allowedContentTypes = [.json, .plainText]
                if p.runModal() == .OK, let u = p.url { try e.jsonl.write(to: u, atomically: true, encoding: .utf8) }
                error = nil
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Import from other agents

private struct ImportTab: View {
    @Environment(AppModel.self) private var model
    @State private var sources: ImportSources?
    @State private var preview: ImportPreview?
    @State private var chosen: Set<String> = []
    @State private var info: String?
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Text("Bring your instructions, memories, skills and MCP servers over from other assistants. You see everything first; credential files are never read, and secret values are left empty for you to re-enter.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                SettingsGroup("Found on this Mac") {
                    ForEach(sources?.sources ?? []) { s in
                        SettingRow(s.label, subtitle: s.path ?? "Not found") {
                            Button("Preview") { Task { await loadPreview(s.id) } }.buttonStyle(GlassButtonStyle()).disabled(!s.found)
                        }
                    }
                }
                if let p = preview {
                    SettingsGroup("Would import from \(p.source)") {
                        ForEach(p.items) { it in
                            SettingBlock {
                                Toggle(isOn: Binding(get: { chosen.contains(it.id) }, set: { v in if v { chosen.insert(it.id) } else { chosen.remove(it.id) } })) {
                                    VStack(alignment: .leading) {
                                        Text("\(it.kind.capitalized): \(it.title)")
                                        Text(it.detail).font(.caption).foregroundStyle(.secondary)
                                        if it.kind != "memory" { Text(it.text.prefix(400)).font(.caption.monospaced()).foregroundStyle(.tertiary).lineLimit(5) }
                                    }
                                }
                            }
                        }
                    }
                    ForEach(p.notes, id: \.self) { n in Text("• " + n).font(.caption).foregroundStyle(.secondary) }
                    Button("Import \(chosen.count) item(s)") { apply(p.source) }.buttonStyle(GlassButtonStyle()).disabled(chosen.isEmpty)
                }
                if let info { SettingStatus(text: info, kind: .good) }
                if let error { SettingStatus(text: error, kind: .bad) }
                if let h = sources?.history, !h.isEmpty {
                    SettingsGroup("Past imports") {
                        ForEach(h) { r in
                            SettingRow("\(r.source): \(r.items.count) item(s)", subtitle: Date(timeIntervalSince1970: r.at).formatted() + (r.reverted ? " · undone" : "")) {
                                if !r.reverted { Button("Undo") { Task { try? await model.bridge?.importRevert(r.id); await load() } }.buttonStyle(GlassButtonStyle()) }
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 28).padding(.bottom, 24).frame(maxWidth: 820, alignment: .leading)
        }
        .task { await load() }
    }
    private func load() async { sources = try? await model.bridge?.importSources() }
    private func loadPreview(_ id: String) async {
        do { preview = try await model.bridge?.importPreview(id); chosen = Set(preview?.items.filter(\.selected).map(\.id) ?? []); info = nil; error = nil }
        catch { self.error = error.localizedDescription }
    }
    private func apply(_ source: String) {
        Task {
            do {
                let r = try await model.bridge?.importApply(source, ids: Array(chosen))
                info = "Imported \(r?.items.count ?? 0) item(s)." + ((r?.errors.isEmpty ?? true) ? "" : " \(r!.errors.count) failed.") + " Approve imported MCP servers in MCP Servers; switch on skills in Learning."
                preview = nil; await load()
            } catch { self.error = error.localizedDescription }
        }
    }
}

@MainActor func pickFolder(_ done: (String) -> Void) {
    let p = NSOpenPanel(); p.canChooseDirectories = true; p.canChooseFiles = false
    if p.runModal() == .OK, let u = p.url { done(u.path) }
}
