// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus static/js/group.js (group chat, parallel / round-robin) with debate rounds. See NOTICE.
import SwiftUI
import JarvisCore

@MainActor @Observable
final class GroupChatModel {
    struct Bubble: Identifiable { let id = UUID(); var speaker: String; var name: String; var text: String; var done: Bool; var error: String? }
    struct Seat: Identifiable, Hashable { let id = UUID(); var model: String?; var persona: String? }
    var seats: [Seat] = [Seat(), Seat()]
    var mode = "round-robin"
    var rounds = 1
    var conclude = false
    var draft = ""
    var bubbles: [Bubble] = []
    var transcript: [GroupTurn] = []
    var running = false
    var error: String?
    var recordID: UUID?                              // its entry in the Crew chats list (nil until the first turn is saved)
    @ObservationIgnored var onTurnFinished: (() -> Void)?
    @ObservationIgnored private var task: Task<Void, Never>?

    var ready: Bool { seats.filter { $0.model != nil }.count >= 2 }

    func send(_ app: AppModel, debateOnly: Bool = false) {
        guard let c = app.bridge, ready else { return }
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        if !debateOnly && text.isEmpty { return }
        if !text.isEmpty {
            transcript.append(GroupTurn(speaker: "user", content: text))
            bubbles.append(Bubble(speaker: "user", name: "You", text: text, done: true))
        }
        draft = ""; error = nil; running = true
        let parts = seats.compactMap { s in s.model.map { GroupParticipant(model: $0, persona: s.persona) } }
        let (t, m, r, cl) = (transcript, mode, rounds, conclude)
        task = Task { [weak self] in
            var open: [String: Int] = [:]
            do {
                for try await ev in try await c.groupStream(participants: parts, transcript: t, mode: m, rounds: r, conclude: cl) {
                    guard let self else { return }
                    guard let sp = ev.speaker else { continue }
                    if ev.start == true { self.bubbles.append(Bubble(speaker: sp, name: ev.name ?? sp, text: "", done: false)); open[sp] = self.bubbles.count - 1 }
                    guard let i = open[sp], i < self.bubbles.count else { continue }
                    if let d = ev.delta { self.bubbles[i].text += d }
                    if let e = ev.error { self.bubbles[i].error = e.message }
                    if ev.done == true {
                        self.bubbles[i].done = true
                        if sp != "summary", let full = ev.text, !full.isEmpty { self.transcript.append(GroupTurn(speaker: sp, content: full)) }
                        open[sp] = nil
                    }
                }
            } catch { self?.error = error.localizedDescription }
            self?.running = false
            self?.onTurnFinished?()
        }
    }

    func stop() { task?.cancel(); running = false }
    func clear() { stop(); bubbles = []; transcript = []; error = nil; recordID = nil }

    /// Continues a saved group chat: its messages, the transcript the models see, and its seats.
    func load(_ r: CrewRunRecord) {
        stop()
        bubbles = r.messages.map { Bubble(speaker: $0.speaker, name: $0.name, text: $0.text, done: true, error: nil) }
        transcript = r.transcript.map { GroupTurn(speaker: $0.speaker, content: $0.text) }
        if !r.seats.isEmpty { seats = r.seats.map { Seat(model: $0.model, persona: $0.persona) } }
        if let m = r.groupMode { mode = m }
        if let n = r.rounds { rounds = n }
        if let c = r.conclude { conclude = c }
        error = r.error; recordID = r.id
    }
}

/// Group chat: several models (each can play a persona) answer in turn or all at once. Lives in Crew → Group chat;
/// the conversation is owned by `CrewModel.group`, so it survives switching screens and is saved to Crew chats.
struct GroupChatTab: View {
    @Environment(AppModel.self) private var model
    @State private var personas: [PersonaRecord] = []
    private var g: GroupChatModel { model.crew.group }

    var body: some View {
        @Bindable var gm = g
        VStack(alignment: .leading, spacing: 12) {
            WorkspaceCard {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach($gm.seats) { $seat in
                        HStack(spacing: 10) {
                            ModelRefPicker(title: "Choose a model", selection: $seat.model)
                            Picker("Persona", selection: $seat.persona) {
                                Text("No persona").tag(String?.none)
                                ForEach(personas) { p in Text(p.characterName.isEmpty ? p.name : p.characterName).tag(String?.some(p.id)) }
                            }
                            .frame(maxWidth: 220)
                            Spacer()
                            if g.seats.count > 2 { Button { g.seats.removeAll { $0.id == seat.id } } label: { Image(systemName: "xmark.circle") }.buttonStyle(.borderless) }
                        }
                    }
                    HStack(spacing: 14) {
                        if g.seats.count < 8 { Button { g.seats.append(.init()) } label: { Label("Add participant", systemImage: "plus") }.buttonStyle(.link) }
                        Button { model.selection = .personas } label: { Label("Edit personas", systemImage: "theatermasks") }.buttonStyle(.link)
                            .help("Personas live under Work → Personas")
                        Spacer()
                        Picker("", selection: $gm.mode) { Text("Take turns").tag("round-robin"); Text("All at once").tag("parallel") }
                            .pickerStyle(.segmented).labelsHidden().frame(width: 220)
                        Stepper("Debate rounds: \(g.rounds)", value: $gm.rounds, in: 1...5).fixedSize()
                        Toggle("Summary", isOn: $gm.conclude).toggleStyle(.switch).help("After the last round, the first participant's model sums up the debate")
                    }
                }
            }
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if g.bubbles.isEmpty {
                            Text("Add two or more models (each can play a persona), then ask a question. Set debate rounds above 1 to let them argue it out.")
                                .foregroundStyle(.secondary).padding(.top, 8)
                        }
                        ForEach(g.bubbles) { b in bubble(b).id(b.id) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .onChange(of: g.bubbles.last?.text) { _, _ in if let id = g.bubbles.last?.id { proxy.scrollTo(id, anchor: .bottom) } }
            }
            if let e = g.error { SettingStatus(text: e, kind: .bad) }
            HStack(alignment: .bottom, spacing: 8) {
                Button { g.clear() } label: { Image(systemName: "trash") }.buttonStyle(.borderless).help("Start over")
                TextField("Message the group…", text: $gm.draft, axis: .vertical).lineLimit(1...5).textFieldStyle(.plain).glassField()
                    .onSubmit { g.send(model) }
                if g.running { Button("Stop") { g.stop() }.buttonStyle(GlassButtonStyle()) }
                else {
                    if !g.transcript.isEmpty { Button("Keep debating") { g.send(model, debateOnly: true) }.buttonStyle(GlassButtonStyle()).disabled(!g.ready) }
                    Button("Send") { g.send(model) }.buttonStyle(GlassButtonStyle(prominent: true)).disabled(!g.ready || g.draft.isEmpty)
                }
            }
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .task { personas = (try? await model.bridge?.personas().personas) ?? [] }
    }

    private func bubble(_ b: GroupChatModel.Bubble) -> some View {
        let mine = b.speaker == "user"
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text(b.name).font(.caption.weight(.semibold)).foregroundStyle(mine ? Theme.accent : (b.speaker == "summary" ? .green : Theme.accent2))
                if !b.done { ProgressView().controlSize(.mini) }
            }
            if b.done && !mine { RichText(key: "grp-\(b.id)", markdown: b.text) } else { Text(b.text).textSelection(.enabled) }
            if let e = b.error { SettingStatus(text: e, kind: .bad) }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(mine ? 0.08 : 0.04), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}
