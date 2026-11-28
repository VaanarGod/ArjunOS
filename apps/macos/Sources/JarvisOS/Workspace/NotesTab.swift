// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus's notes board (frontend notes feature: Keep-style cards, markdown checklists, pin, archive, colours,
// labels, due-date reminders, version history). See NOTICE.
import SwiftUI
import JarvisCore

@MainActor @Observable
final class NotesModel {
    var notes: [NoteRecord] = []
    var labels: [String] = []
    var tasks: [OpenTask] = []
    var query = ""
    var showArchived = false
    var label: String?
    var editing: NoteRecord?
    var quickTitle = ""
    var error: String?

    var shown: [NoteRecord] { label.map { l in notes.filter { $0.label == l } } ?? notes }

    func load(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do {
            let l = try await c.notes(archived: showArchived, query: query); notes = l.notes; labels = l.labels
            tasks = try await c.openTasks(); error = nil
        } catch { self.error = error.localizedDescription }
    }

    func quickAdd(_ app: AppModel, checklist: Bool) async {
        guard let c = app.bridge else { return }
        let t = quickTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            let n = try await c.createNote(.init(title: checklist ? t : "", content: checklist ? "- [ ] " : t, label: label))
            quickTitle = ""; await load(app); if checklist { editing = n }
        } catch { self.error = error.localizedDescription }
    }

    func toggle(_ app: AppModel, _ n: NoteRecord, _ item: NoteItem) async {
        guard let c = app.bridge else { return }
        do { let r = try await c.toggleNoteItem(n.id, index: item.index, text: item.text, done: !item.done); replace(r.note); tasks = (try? await c.openTasks()) ?? tasks }
        catch { self.error = error.localizedDescription; await load(app) }
    }

    func patch(_ app: AppModel, _ n: NoteRecord, _ p: BridgeClient.KeepNotePatch) async {
        guard let c = app.bridge else { return }
        do { replace(try await c.updateNote(n.id, p)); await load(app) } catch { self.error = error.localizedDescription }
    }

    func delete(_ app: AppModel, _ n: NoteRecord) async {
        guard let c = app.bridge else { return }
        do { try await c.deleteNote(n.id); await load(app) } catch { self.error = error.localizedDescription }
    }

    func replace(_ n: NoteRecord) { if let i = notes.firstIndex(where: { $0.id == n.id }) { notes[i] = n } }

    static func tint(_ c: String?) -> Color {
        switch c { case "red": .red; case "orange": .orange; case "yellow": .yellow; case "green": .green; case "blue": .blue; case "purple": .purple; default: .clear }
    }
}

struct NotesTab: View {
    @Environment(AppModel.self) private var model
    @State private var nm = NotesModel()
    private let columns = [GridItem(.adaptive(minimum: 230, maximum: 340), spacing: 12, alignment: .top)]

    var body: some View {
        @Bindable var n = nm
        HStack(alignment: .top, spacing: 14) {
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 8) {
                    TextField("Take a note…", text: $n.quickTitle).textFieldStyle(.plain).glassField()
                        .onSubmit { Task { await nm.quickAdd(model, checklist: false) } }
                    Button { Task { await nm.quickAdd(model, checklist: true) } } label: { Label("Checklist", systemImage: "checklist") }.buttonStyle(GlassButtonStyle())
                    Button { Task { await nm.quickAdd(model, checklist: false) } } label: { Label("Note", systemImage: "note.text.badge.plus") }
                        .buttonStyle(GlassButtonStyle(prominent: true)).disabled(n.quickTitle.isEmpty)
                }
                HStack(spacing: 8) {
                    TextField("Search notes", text: $n.query).textFieldStyle(.roundedBorder).frame(maxWidth: 240)
                        .onSubmit { Task { await nm.load(model) } }
                    Picker("Label", selection: $n.label) { Text("All labels").tag(String?.none); ForEach(nm.labels, id: \.self) { Text($0).tag(String?.some($0)) } }.frame(maxWidth: 200)
                    Toggle("Archive", isOn: $n.showArchived).toggleStyle(.switch)
                    Spacer()
                }
                if let e = nm.error { SettingStatus(text: e, kind: .bad) }
                ScrollView {
                    LazyVGrid(columns: columns, alignment: .leading, spacing: 12) {
                        ForEach(nm.shown) { note in card(note) }
                    }
                    if nm.shown.isEmpty { Text(nm.showArchived ? "No archived notes." : "No notes yet. Type above to add one, or start a checklist.").foregroundStyle(.secondary).padding(.top, 20) }
                }
            }
            todoColumn.frame(width: 260)
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .task(id: "\(nm.showArchived)") { await nm.load(model) }
        .sheet(item: $n.editing) { note in NoteEditor(note: note, notes: nm) }
    }

    private func card(_ note: NoteRecord) -> some View {
        WorkspaceCard {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    if !note.title.isEmpty { Text(note.title).font(.headline).lineLimit(2) }
                    Spacer()
                    if note.pinned { Image(systemName: "pin.fill").foregroundStyle(Theme.accent) }
                }
                if !note.prose.isEmpty { Text(note.prose).font(.callout).lineLimit(8).foregroundStyle(.primary.opacity(0.9)) }
                ForEach(note.items.prefix(10), id: \.self) { item in
                    Button { Task { await nm.toggle(model, note, item) } } label: {
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Image(systemName: item.done ? "checkmark.square.fill" : "square").foregroundStyle(item.done ? .secondary : Theme.accent)
                            Text(item.text).strikethrough(item.done).foregroundStyle(item.done ? .secondary : .primary).lineLimit(2)
                        }.padding(.leading, CGFloat(item.indent) * 14)
                    }.buttonStyle(.plain)
                }
                if note.items.count > 10 { Text("+\(note.items.count - 10) more").font(.caption).foregroundStyle(.secondary) }
                HStack(spacing: 8) {
                    if let d = note.dueDate { Label(d.replacingOccurrences(of: "T", with: " "), systemImage: "bell").font(.caption) }
                    if let r = note.repeat, r != "none" { Text(r.capitalized).font(.caption).foregroundStyle(.secondary) }
                    if let l = note.label { Text(l).font(.caption).padding(.horizontal, 6).padding(.vertical, 1).background(.white.opacity(0.08), in: Capsule()) }
                    Spacer()
                }
            }
        }
        .overlay(alignment: .leading) { RoundedRectangle(cornerRadius: 2).fill(NotesModel.tint(note.color)).frame(width: 4).padding(.vertical, 10) }
        .contentShape(Rectangle())
        .onTapGesture { nm.editing = note }
        .contextMenu {
            Button(note.pinned ? "Unpin" : "Pin") { Task { await nm.patch(model, note, .init(pinned: !note.pinned)) } }
            Button(note.archived ? "Unarchive" : "Archive") { Task { await nm.patch(model, note, .init(archived: !note.archived)) } }
            Divider()
            Button("Delete", role: .destructive) { Task { await nm.delete(model, note) } }
        }
    }

    private var todoColumn: some View {
        WorkspaceCard {
            VStack(alignment: .leading, spacing: 8) {
                Label("To-dos", systemImage: "checklist").font(.headline)
                Text("Every open checklist item across your notes.").font(.caption).foregroundStyle(.secondary)
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 6) {
                        ForEach(nm.tasks) { t in
                            Button {
                                guard let note = nm.notes.first(where: { $0.id == t.noteId }), let item = note.items.first(where: { $0.index == t.index }) else { return }
                                Task { await nm.toggle(model, note, item) }
                            } label: {
                                HStack(alignment: .firstTextBaseline, spacing: 6) {
                                    Image(systemName: "square").foregroundStyle(Theme.accent)
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(t.text).lineLimit(2)
                                        Text(t.noteTitle.isEmpty ? "Untitled note" : t.noteTitle).font(.caption2).foregroundStyle(.secondary)
                                    }
                                }
                            }.buttonStyle(.plain)
                        }
                        if nm.tasks.isEmpty { Text("Nothing to do.").foregroundStyle(.secondary) }
                    }
                }
            }
        }
    }
}

/// Edit one note: title, markdown body (checklists are `- [ ]` lines), colour, label, due date and repeat, history.
private struct NoteEditor: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let note: NoteRecord
    let notes: NotesModel
    @State private var title = ""
    @State private var content = ""
    @State private var label = ""
    @State private var color: String?
    @State private var hasDue = false
    @State private var due = Date()
    @State private var rep = "none"
    @State private var newItem = ""
    @State private var versions: [NoteVersion] = []
    @State private var error: String?
    @State private var current: NoteRecord?

    private static let dueFormat: DateFormatter = { let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd'T'HH:mm"; f.locale = Locale(identifier: "en_US_POSIX"); return f }()

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            TextField("Title", text: $title).font(.title3.bold()).textFieldStyle(.plain)
            TextEditor(text: $content).font(.body.monospaced()).frame(minHeight: 220).glassEditor()
            HStack(spacing: 8) {
                TextField("Add a checklist item", text: $newItem).textFieldStyle(.roundedBorder).onSubmit { add() }
                Button("Add") { add() }.disabled(newItem.isEmpty)
            }
            HStack(spacing: 10) {
                Picker("Colour", selection: $color) {
                    Text("None").tag(String?.none)
                    ForEach(["red", "orange", "yellow", "green", "blue", "purple"], id: \.self) { Text($0.capitalized).tag(String?.some($0)) }
                }.frame(width: 170)
                TextField("Label", text: $label).textFieldStyle(.roundedBorder).frame(width: 140)
                Toggle("Remind me", isOn: $hasDue).toggleStyle(.switch)
                if hasDue {
                    DatePicker("", selection: $due).labelsHidden()
                    Picker("Repeat", selection: $rep) { ForEach(["none", "daily", "weekly", "monthly", "yearly"], id: \.self) { Text($0.capitalized).tag($0) } }.frame(width: 150)
                }
            }
            if !versions.isEmpty {
                Menu("History (\(versions.count))") {
                    ForEach(versions) { v in Button("\(v.at.replacingOccurrences(of: "T", with: " ")) · \(v.title.isEmpty ? "untitled" : v.title)") { restore(v) } }
                }.fixedSize()
            }
            if let e = error { SettingStatus(text: e, kind: .bad) }
            Text("Checklist items are lines that start with \"- [ ] \". Reminders appear as notifications from ArjunOS.").font(.caption).foregroundStyle(.secondary)
            HStack {
                Button("Delete", role: .destructive) { Task { await notes.delete(model, note); dismiss() } }
                Spacer()
                Button("Cancel") { dismiss() }
                Button("Save") { save() }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
            }
        }
        .padding(20).frame(width: 640)
        .onAppear {
            title = note.title; content = note.content; label = note.label ?? ""; color = note.color; rep = note.repeat ?? "none"
            if let d = note.dueDate { hasDue = true; due = Self.dueFormat.date(from: d.count == 10 ? d + "T09:00" : d) ?? Date() }
            current = note
            Task { versions = (try? await model.bridge?.noteVersions(note.id)) ?? [] }
        }
    }

    private func add() {
        let t = newItem.trimmingCharacters(in: .whitespaces); guard !t.isEmpty else { return }
        if !content.isEmpty && !content.hasSuffix("\n") { content += "\n" }
        content += "- [ ] \(t)\n"; newItem = ""
    }

    private func save() {
        guard let c = model.bridge, let base = current else { return }
        let p = BridgeClient.KeepNotePatch(title: title, content: content, color: .some(color), label: .some(label.isEmpty ? nil : label),
                                       dueDate: .some(hasDue ? Self.dueFormat.string(from: due) : nil), repeat: hasDue ? rep : "none",
                                       baseUpdatedAt: base.updatedAt)
        Task {
            do { _ = try await c.updateNote(note.id, p); await notes.load(model); dismiss() }
            catch { self.error = "Couldn't save: \(error.localizedDescription) Reopen the note to see the latest version." }
        }
    }

    private func restore(_ v: NoteVersion) {
        guard let c = model.bridge else { return }
        Task {
            do { let n = try await c.restoreNoteVersion(note.id, version: v.id); current = n; title = n.title; content = n.content; await notes.load(model) }
            catch { self.error = error.localizedDescription }
        }
    }
}
