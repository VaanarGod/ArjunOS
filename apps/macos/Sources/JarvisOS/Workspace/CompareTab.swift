// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus static/js/compare (panes, blind vote, scoreboard, synthesis). See NOTICE.
import SwiftUI
import JarvisCore

@MainActor @Observable
final class CompareModel {
    struct Pane: Identifiable { let id: Int; var text = ""; var model: String?; var running = false; var seconds: Double?; var firstToken: Double?; var error: String? }
    var picks: [String?] = [nil, nil]
    var prompt = ""
    var blind = true
    var parallel = true
    var panes: [Pane] = []
    var compareID: String?
    var asked = ""
    var vote: VoteResult?
    var synthModel: String?
    var synthesis = ""
    var synthesizing = false
    var scoreboard: [ScoreRow] = []
    var error: String?
    @ObservationIgnored private var task: Task<Void, Never>?

    var running: Bool { panes.contains { $0.running } }

    func run(_ app: AppModel) {
        guard let c = app.bridge else { return }
        let models = picks.compactMap { $0 }
        guard models.count >= 2, !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        task?.cancel()
        asked = prompt; vote = nil; synthesis = ""; error = nil; compareID = nil
        panes = models.indices.map { Pane(id: $0) }
        let (p, b, par) = (prompt, blind, parallel)
        task = Task { [weak self] in
            do {
                for try await ev in try await c.compareStream(prompt: p, models: models, blind: b, parallel: par) {
                    guard let self else { return }
                    if let id = ev.id, ev.slots != nil { self.compareID = id }
                    guard let s = ev.slot, s < self.panes.count else { continue }
                    if ev.start == true { self.panes[s].running = true; self.panes[s].model = ev.model }
                    if let d = ev.delta { self.panes[s].text += d }
                    if let e = ev.error { self.panes[s].error = e.message }
                    if ev.done == true { self.panes[s].running = false; self.panes[s].seconds = ev.seconds; self.panes[s].firstToken = ev.firstTokenS }
                }
            } catch { self?.error = error.localizedDescription }
            self?.panes.indices.forEach { self?.panes[$0].running = false }
        }
        prompt = ""
    }

    func stop() { task?.cancel() }

    func cast(_ app: AppModel, slot: Int?) async {
        guard let c = app.bridge, let id = compareID else { return }
        do {
            let v = try await c.vote(id, slot: slot); vote = v
            for i in panes.indices where i < v.revealed.count { panes[i].model = v.revealed[i] }
            scoreboard = try await c.scoreboard()
        } catch { self.error = error.localizedDescription }
    }

    func synthesize(_ app: AppModel) {
        guard let c = app.bridge, let m = synthModel ?? picks.compactMap({ $0 }).first else { return }
        synthesis = ""; synthesizing = true
        let answers = panes.map(\.text), q = asked
        Task { [weak self] in
            do { for try await ev in try await c.synthesizeStream(model: m, prompt: q, answers: answers) { if let d = ev.delta { self?.synthesis += d } } }
            catch { self?.error = error.localizedDescription }
            self?.synthesizing = false
        }
    }

    func loadScores(_ app: AppModel) async { if let c = app.bridge { scoreboard = (try? await c.scoreboard()) ?? [] } }
}

struct CompareTab: View {
    @Environment(AppModel.self) private var model
    @State private var cmp = CompareModel()
    @State private var showScores = false

    var body: some View {
        @Bindable var c = cmp
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                ForEach(c.picks.indices, id: \.self) { i in
                    ModelRefPicker(title: "Model \(Character(UnicodeScalar(65 + i)!))", selection: $c.picks[i])
                }
                if c.picks.count < 4 { Button { c.picks.append(nil) } label: { Image(systemName: "plus.circle") }.buttonStyle(.borderless).help("Add a model") }
                if c.picks.count > 2 { Button { c.picks.removeLast() } label: { Image(systemName: "minus.circle") }.buttonStyle(.borderless).help("Remove the last model") }
                Spacer()
                Toggle("Blind", isOn: $c.blind).toggleStyle(.switch).help("Hide which model wrote which answer until you vote")
                Toggle("Parallel", isOn: $c.parallel).toggleStyle(.switch).help("Off: one model at a time (easier on a Mac running local models)")
                Button("Scoreboard") { Task { await cmp.loadScores(model); showScores = true } }.buttonStyle(GlassButtonStyle())
            }
            if !cmp.asked.isEmpty { Text(cmp.asked).font(.callout).foregroundStyle(.secondary).lineLimit(3) }
            if cmp.panes.isEmpty {
                WorkspaceCard { Text("Pick two to four models, type a prompt, and compare their answers side by side. With Blind on, you vote before you see which model was which.").foregroundStyle(.secondary) }
            } else {
                HStack(alignment: .top, spacing: 12) {
                    ForEach(cmp.panes) { p in pane(p) }
                }
                .frame(maxHeight: .infinity)
                if !cmp.running && cmp.compareID != nil { voteBar }
                if !cmp.synthesis.isEmpty || cmp.synthesizing {
                    WorkspaceCard {
                        VStack(alignment: .leading, spacing: 6) {
                            Label("Synthesis", systemImage: "sparkles").font(.headline)
                            if cmp.synthesizing { Text(cmp.synthesis).textSelection(.enabled) } else { RichText(key: "synth-\(cmp.compareID ?? "")", markdown: cmp.synthesis) }
                        }
                    }.frame(maxHeight: 260)
                }
            }
            if let e = cmp.error { SettingStatus(text: e, kind: .bad) }
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Ask every model the same thing…", text: $c.prompt, axis: .vertical).lineLimit(1...6).textFieldStyle(.plain).glassField()
                    .onSubmit { cmp.run(model) }
                if cmp.running { Button("Stop") { cmp.stop() }.buttonStyle(GlassButtonStyle()) }
                else { Button("Compare") { cmp.run(model) }.buttonStyle(GlassButtonStyle(prominent: true)).disabled(c.picks.compactMap { $0 }.count < 2 || c.prompt.isEmpty) }
            }
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .sheet(isPresented: $showScores) { ScoreboardSheet(rows: cmp.scoreboard) }
    }

    private func pane(_ p: CompareModel.Pane) -> some View {
        WorkspaceCard {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(cmp.blind && cmp.vote == nil ? "Answer \(Character(UnicodeScalar(65 + p.id)!))" : (p.model.map(ModelRefs.label) ?? "Answer"))
                        .font(.headline)
                    Spacer()
                    if p.running { ProgressView().controlSize(.small) }
                    else if let s = p.seconds { Text(String(format: "%.1fs", s)).font(.caption.monospacedDigit()).foregroundStyle(.secondary) }
                }
                ScrollView {
                    if p.running { Text(p.text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                    else { RichText(key: "cmp-\(cmp.compareID ?? "")-\(p.id)", markdown: p.text) }
                    if let e = p.error { SettingStatus(text: e, kind: .bad) }
                }
            }
        }
    }

    @ViewBuilder private var voteBar: some View {
        @Bindable var c = cmp
        HStack(spacing: 8) {
            if let v = cmp.vote {
                Label(v.winner == "tie" ? "You called it a tie." : "You picked \(ModelRefs.label(v.winner)).", systemImage: "checkmark.seal.fill").foregroundStyle(.green)
            } else {
                Text("Which is better?").foregroundStyle(.secondary)
                ForEach(cmp.panes) { p in
                    Button("\(Character(UnicodeScalar(65 + p.id)!))") { Task { await cmp.cast(model, slot: p.id) } }.buttonStyle(GlassButtonStyle())
                }
                Button("Tie") { Task { await cmp.cast(model, slot: nil) } }.buttonStyle(GlassButtonStyle())
            }
            Spacer()
            ModelRefPicker(title: "Synthesis model", selection: $c.synthModel)
            Button { cmp.synthesize(model) } label: { Label("Synthesize", systemImage: "sparkles") }.buttonStyle(GlassButtonStyle()).disabled(cmp.synthesizing)
        }
    }
}

private struct ScoreboardSheet: View {
    @Environment(\.dismiss) private var dismiss
    let rows: [ScoreRow]
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Scoreboard").font(.title3.bold())
            if rows.isEmpty { Text("No votes yet.").foregroundStyle(.secondary) }
            Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 6) {
                GridRow { Text("Model").bold(); Text("Win rate").bold(); Text("W").bold(); Text("L").bold(); Text("T").bold() }
                ForEach(rows) { r in
                    GridRow {
                        Text(ModelRefs.label(r.model)); Text("\(Int((r.winRate * 100).rounded()))%").monospacedDigit()
                        Text("\(r.wins)"); Text("\(r.losses)"); Text("\(r.ties)")
                    }
                }
            }
            HStack { Spacer(); Button("Done") { dismiss() }.keyboardShortcut(.defaultAction).buttonStyle(GlassButtonStyle(prominent: true)) }
        }
        .padding(24).frame(width: 460)
    }
}
