// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus's document editor (static/js/document: library, editor, AI updates with diff, suggestion cards,
// version history). See NOTICE.
import SwiftUI
import JarvisCore

@MainActor @Observable
final class DocumentsModel {
    var library: [DocSummary] = []
    var doc: DocRecord?
    var text = ""                          // what the editor shows (may be ahead of doc.content until saved)
    var title = ""
    var instruction = ""
    var modelRef: String?
    var suggestMode = false
    var streaming = ""
    var running = false
    var suggestions: [DocSuggestion] = []
    var lastChange: (before: String, after: String)?
    var versions: [DocVersionRow] = []
    var status: String?
    var error: String?
    @ObservationIgnored private var task: Task<Void, Never>?

    var dirty: Bool { doc.map { $0.content != text || $0.title != title } ?? false }

    func load(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do { library = try await c.documents() } catch { self.error = error.localizedDescription }
        if doc == nil, let first = library.first { await open(app, first.id) }
    }

    func open(_ app: AppModel, _ id: String) async {
        guard let c = app.bridge else { return }
        if dirty { await save(app) }
        do { let d = try await c.document(id); show(d); suggestions = []; lastChange = nil; versions = (try? await c.documentVersions(id)) ?? [] }
        catch { self.error = error.localizedDescription }
    }

    func show(_ d: DocRecord) { doc = d; text = d.content; title = d.title }

    func new(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do { let d = try await c.createDocument(title: "Untitled"); await load(app); await open(app, d.id) } catch { self.error = error.localizedDescription }
    }

    func save(_ app: AppModel) async {
        guard let c = app.bridge, let d = doc, dirty else { return }
        do {
            let s = try await c.saveDocument(d.id, title: title, content: text, baseVersion: d.version)
            doc = s; status = "Saved version \(s.version)"; error = nil
            library = (try? await c.documents()) ?? library; versions = (try? await c.documentVersions(d.id)) ?? versions
        } catch { self.error = "Couldn't save: \(error.localizedDescription) Your text is still here; copy it before reloading." }
    }

    func runAI(_ app: AppModel) {
        guard let c = app.bridge, let m = modelRef ?? ModelRefs.all(app).first?.ref else { error = "Pick a model first."; return }
        let ask = instruction.trimmingCharacters(in: .whitespacesAndNewlines); guard !ask.isEmpty else { return }
        task = Task {
            await save(app)
            guard let d = doc else { return }
            running = true; streaming = ""; error = nil; status = nil; suggestions = []
            defer { running = false }
            do {
                for try await ev in try await c.documentAIStream(d.id, model: m, instruction: ask, suggest: suggestMode, baseVersion: d.version) {
                    if let s = ev.delta { streaming += s }
                    if let e = ev.error, ev.done != true { error = e.text }
                    guard ev.done == true else { continue }
                    switch ev.action {
                    case "edit", "rewrite":
                        if let nd = ev.document { lastChange = (ev.previous ?? d.content, nd.content); show(nd) }
                        status = ev.action == "edit" ? "Applied \(ev.applied ?? 0) change(s). You can undo from History." : "Rewrote the document. You can undo from History."
                        instruction = ""
                    case "suggest":
                        suggestions = ev.suggestions ?? []; status = suggestions.isEmpty ? "No suggestions." : "\(suggestions.count) suggestion(s). Accept or dismiss each one."
                    case "failed":
                        error = (ev.error?.text ?? "Nothing was changed.") + ((ev.invalid?.isEmpty == false) ? " The model's FIND text didn't match the document exactly." : "")
                    default:
                        status = ev.reply.map { "The model answered without editing: \($0.prefix(300))" } ?? "Nothing was changed."
                    }
                }
            } catch { self.error = error.localizedDescription }
            versions = (try? await c.documentVersions(d.id)) ?? versions
            library = (try? await c.documents()) ?? library
        }
    }

    func stop() { task?.cancel(); running = false }

    func accept(_ app: AppModel, _ s: DocSuggestion) async {
        guard let c = app.bridge, let d = doc else { return }
        do {
            let nd = try await c.applySuggestion(d.id, find: s.find, replace: s.replace, baseVersion: d.version)
            lastChange = (d.content, nd.content); show(nd); suggestions.removeAll { $0.id == s.id }
            versions = (try? await c.documentVersions(d.id)) ?? versions
        } catch { self.error = error.localizedDescription }
    }

    func restore(_ app: AppModel, _ n: Int) async {
        guard let c = app.bridge, let d = doc else { return }
        do { show(try await c.restoreDocument(d.id, version: n)); lastChange = nil; versions = (try? await c.documentVersions(d.id)) ?? versions; status = "Restored version \(n)." }
        catch { self.error = error.localizedDescription }
    }

    func delete(_ app: AppModel, _ id: String) async {
        guard let c = app.bridge else { return }
        do { try await c.deleteDocument(id); if doc?.id == id { doc = nil; text = ""; title = "" }; await load(app) } catch { self.error = error.localizedDescription }
    }

    /// Lines that changed in the last AI edit (Odysseus shows a line diff before you move on).
    var changedLines: [(old: String?, new: String?)] {
        guard let ch = lastChange else { return [] }
        let a = ch.before.components(separatedBy: "\n"), b = ch.after.components(separatedBy: "\n")
        let diff = b.difference(from: a)
        var out: [(old: String?, new: String?)] = []
        for c in diff { switch c { case .remove(_, let l, _): out.append((old: l, new: nil)); case .insert(_, let l, _): out.append((old: nil, new: l)) } }
        return Array(out.prefix(40))
    }
}

struct DocumentsTab: View {
    @Environment(AppModel.self) private var model
    @State private var dm = DocumentsModel()

    var body: some View {
        @Bindable var d = dm
        HStack(alignment: .top, spacing: 12) {
            libraryColumn.frame(width: 220)
            VStack(alignment: .leading, spacing: 10) {
                if dm.doc != nil {
                    HStack {
                        TextField("Title", text: $d.title).font(.title3.bold()).textFieldStyle(.plain)
                        Spacer()
                        if dm.dirty { Text("Unsaved").font(.caption).foregroundStyle(.orange) }
                        Menu("History") {
                            ForEach(dm.versions) { v in Button("v\(v.n) · \(v.summary) · \(v.at.replacingOccurrences(of: "T", with: " "))") { Task { await dm.restore(model, v.n) } } }
                        }.fixedSize()
                        Button("Save") { Task { await dm.save(model) } }.buttonStyle(GlassButtonStyle()).keyboardShortcut("s", modifiers: .command).disabled(!dm.dirty)
                    }
                    TextEditor(text: $d.text).font(.body.monospaced()).glassEditor().frame(maxHeight: .infinity)
                    aiBar
                    if let s = dm.status { SettingStatus(text: s, kind: .good) }
                    if let e = dm.error { SettingStatus(text: e, kind: .bad) }
                } else {
                    WorkspaceCard { Text("Documents you write with the AI. Ask it to edit (it changes only the exact text it names, and every change is a new version you can undo) or to suggest changes you accept one by one.").foregroundStyle(.secondary) }
                    Spacer()
                }
            }
            if !dm.suggestions.isEmpty || !dm.changedLines.isEmpty || dm.running { sideColumn.frame(width: 300) }
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .task { await dm.load(model) }
    }

    private var libraryColumn: some View {
        WorkspaceCard {
            VStack(alignment: .leading, spacing: 6) {
                Button { Task { await dm.new(model) } } label: { Label("New document", systemImage: "doc.badge.plus") }.buttonStyle(GlassButtonStyle(prominent: true))
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(dm.library) { row in
                            Button { Task { await dm.open(model, row.id) } } label: {
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(row.title).lineLimit(1)
                                    Text("\(row.words) words · v\(row.version)").font(.caption2).foregroundStyle(.secondary)
                                }.frame(maxWidth: .infinity, alignment: .leading).padding(6)
                                .background(dm.doc?.id == row.id ? Theme.accent.opacity(0.18) : .clear, in: RoundedRectangle(cornerRadius: 6))
                            }.buttonStyle(.plain)
                            .contextMenu { Button("Delete", role: .destructive) { Task { await dm.delete(model, row.id) } } }
                        }
                    }
                }
            }
        }
    }

    private var aiBar: some View {
        @Bindable var d = dm
        return HStack(alignment: .bottom, spacing: 8) {
            TextField(dm.suggestMode ? "What should it review? (e.g. tighten the intro)" : "Tell the AI what to change…", text: $d.instruction, axis: .vertical)
                .lineLimit(1...4).textFieldStyle(.plain).glassField().onSubmit { dm.runAI(model) }
            Picker("", selection: $d.suggestMode) { Text("Edit").tag(false); Text("Suggest").tag(true) }.pickerStyle(.segmented).frame(width: 140).labelsHidden()
            ModelRefPicker(title: "Model", selection: $d.modelRef)
            if dm.running { Button("Stop") { dm.stop() }.buttonStyle(GlassButtonStyle()) }
            else { Button(dm.suggestMode ? "Suggest" : "Apply") { dm.runAI(model) }.buttonStyle(GlassButtonStyle(prominent: true)).disabled(d.instruction.isEmpty) }
        }
    }

    private var sideColumn: some View {
        WorkspaceCard {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if dm.running {
                        Label("Working…", systemImage: "sparkles").font(.headline)
                        Text(dm.streaming.suffix(1200)).font(.caption.monospaced()).foregroundStyle(.secondary)
                    }
                    if !dm.suggestions.isEmpty {
                        Label("Suggestions", systemImage: "text.bubble").font(.headline)
                        ForEach(dm.suggestions) { s in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(s.find).strikethrough().foregroundStyle(.red.opacity(0.85)).font(.callout).lineLimit(6)
                                Text(s.replace).foregroundStyle(.green).font(.callout).lineLimit(6)
                                Text(s.reason).font(.caption).foregroundStyle(.secondary)
                                HStack {
                                    Button("Accept") { Task { await dm.accept(model, s) } }.buttonStyle(GlassButtonStyle(prominent: true))
                                    Button("Dismiss") { dm.suggestions.removeAll { $0.id == s.id } }.buttonStyle(GlassButtonStyle())
                                }
                            }
                            Divider()
                        }
                    }
                    if !dm.changedLines.isEmpty {
                        Label("Last change", systemImage: "plusminus").font(.headline)
                        ForEach(Array(dm.changedLines.enumerated()), id: \.offset) { _, l in
                            if let o = l.old { Text("− " + o).font(.caption.monospaced()).foregroundStyle(.red.opacity(0.85)) }
                            if let n = l.new { Text("+ " + n).font(.caption.monospaced()).foregroundStyle(.green) }
                        }
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}
