// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus's research panel (static/js/research: start, live progress, library, follow-up research). See NOTICE.
import SwiftUI
import JarvisCore

@MainActor @Observable
final class ResearchModel {
    var query = ""
    var followUp = ""
    var modelRef: String?
    var rounds = 0                       // 0 = Auto (the model decides when it has enough, at most 20 rounds)
    var minutes = 5
    var library: [ResearchRow] = []
    var selectedID: String?
    var current: ResearchReport?
    var error: String?
    @ObservationIgnored private var poll: Task<Void, Never>?

    func load(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do { library = try await c.researchLibrary() } catch { self.error = error.localizedDescription }
        if selectedID == nil, let first = library.first { open(app, first.id) }
    }

    func start(_ app: AppModel, followingUp parent: String? = nil) {
        guard let c = app.bridge, let m = modelRef ?? ModelRefs.all(app).first?.ref else { error = "Pick a model first."; return }
        let q = (parent == nil ? query : followUp).trimmingCharacters(in: .whitespacesAndNewlines)
        guard q.count >= 3 else { return }
        error = nil
        Task {
            do {
                let s = try await c.startResearch(.init(query: q, model: m, maxRounds: rounds, maxTime: minutes * 60, continueFrom: parent))
                if parent == nil { query = "" } else { followUp = "" }
                await load(app); open(app, s.id)
            } catch { self.error = error.localizedDescription }
        }
    }

    func open(_ app: AppModel, _ id: String) {
        selectedID = id; poll?.cancel()
        guard let c = app.bridge else { return }
        poll = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                do {
                    let r = try await c.research(id)
                    guard self.selectedID == id else { return }
                    self.current = r
                    if !r.isRunning { await self.refreshRow(app); return }
                } catch { self.error = error.localizedDescription; return }
                try? await Task.sleep(for: .seconds(1.5))
            }
        }
    }

    private func refreshRow(_ app: AppModel) async { if let c = app.bridge { library = (try? await c.researchLibrary()) ?? library } }

    func cancel(_ app: AppModel) { guard let c = app.bridge, let id = current?.id else { return }; Task { try? await c.cancelResearch(id) } }

    func delete(_ app: AppModel, _ id: String) {
        guard let c = app.bridge else { return }
        Task {
            do { try await c.deleteResearch(id) } catch { self.error = error.localizedDescription }
            if selectedID == id { selectedID = nil; current = nil }
            await load(app)
        }
    }

    static func phaseText(_ p: ResearchProgress?) -> String {
        guard let p else { return "Starting…" }
        let round = p.round.map { " · round \($0)" } ?? ""
        switch p.phase {
        case "planning": return "Planning the research"
        case "searching": return "Searching the web" + round + (p.queryPreview.map { ": \($0)" } ?? "")
        case "reading", "navigating": return "Reading " + (p.title ?? p.url ?? "sources") + round
        case "analyzing": return p.message ?? ("Analysing what it found" + round)
        case "writing": return "Writing the report"
        case "error": return p.message ?? "Something went wrong"
        default: return "Working…"
        }
    }
}

struct ResearchTab: View {
    @Environment(AppModel.self) private var model
    @State private var rm = ResearchModel()

    var body: some View {
        @Bindable var r = rm
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .bottom, spacing: 8) {
                TextField("What should I research? It searches the web, reads the pages and writes a cited report.", text: $r.query, axis: .vertical)
                    .lineLimit(1...4).textFieldStyle(.plain).glassField().onSubmit { rm.start(model) }
                ModelRefPicker(title: "Model", selection: $r.modelRef)
                Picker("Rounds", selection: $r.rounds) { Text("Auto").tag(0); ForEach([1, 2, 3, 5, 8, 12], id: \.self) { Text("\($0)").tag($0) } }
                    .frame(width: 120).help("How many search rounds. Auto lets the model decide when it has enough.")
                Picker("Limit", selection: $r.minutes) { ForEach([2, 5, 10, 20, 30], id: \.self) { Text("\($0) min").tag($0) } }.frame(width: 120)
                Button("Research") { rm.start(model) }.buttonStyle(GlassButtonStyle(prominent: true)).disabled(r.query.count < 3 || model.offlineMode)
            }
            if model.offlineMode { SettingStatus(text: "Offline mode is on. Deep research needs the web, so it is turned off.", kind: .warning) }
            if let e = rm.error { SettingStatus(text: e, kind: .bad) }
            HStack(alignment: .top, spacing: 12) {
                libraryList.frame(width: 250)
                detail.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .task { await rm.load(model) }
    }

    private var libraryList: some View {
        WorkspaceCard {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 4) {
                    if rm.library.isEmpty { Text("Your reports will appear here.").foregroundStyle(.secondary) }
                    ForEach(rm.library) { row in
                        Button { rm.open(model, row.id) } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(row.query).lineLimit(2).frame(maxWidth: .infinity, alignment: .leading)
                                HStack(spacing: 6) {
                                    if row.status == "running" { ProgressView().controlSize(.mini) }
                                    Text(row.status == "done" ? "\(row.sources) sources" : row.status.capitalized)
                                    if row.parent != nil { Text("· follow-up") }
                                }.font(.caption).foregroundStyle(.secondary)
                            }
                            .padding(8)
                            .background(rm.selectedID == row.id ? Theme.accent.opacity(0.18) : .clear, in: RoundedRectangle(cornerRadius: 8))
                        }
                        .buttonStyle(.plain)
                        .contextMenu { Button("Delete", role: .destructive) { rm.delete(model, row.id) } }
                    }
                }
            }
        }
    }

    @ViewBuilder private var detail: some View {
        @Bindable var r = rm
        if let rep = rm.current {
            WorkspaceCard {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        Text(rep.query).font(.headline).lineLimit(2)
                        Spacer()
                        if let m = rep.model { Text(ModelRefs.label(m)).font(.caption).foregroundStyle(.secondary) }
                        if rep.isRunning { Button("Stop") { rm.cancel(model) }.buttonStyle(GlassButtonStyle()) }
                    }
                    if rep.isRunning {
                        HStack(spacing: 8) {
                            ProgressView().controlSize(.small)
                            Text(ResearchModel.phaseText(rep.progress)).foregroundStyle(.secondary).lineLimit(1)
                            Spacer()
                            if let n = rep.progress?.totalSources { Text("\(n) pages").font(.caption.monospacedDigit()).foregroundStyle(.secondary) }
                        }
                    }
                    if let e = rep.error { SettingStatus(text: e, kind: .bad) }
                    if rep.status == "cancelled" { SettingStatus(text: "Stopped before it finished.", kind: .warning) }
                    ScrollView {
                        VStack(alignment: .leading, spacing: 12) {
                            if let md = rep.report { RichText(key: "research-\(rep.id)", markdown: md) }
                            else if !rep.isRunning, let fs = rep.findings, !fs.isEmpty {
                                Text("No report was written, but these were gathered:").foregroundStyle(.secondary)
                                ForEach(Array(fs.enumerated()), id: \.offset) { _, f in Text("• " + (f.summary ?? f.title ?? f.url ?? "")).font(.callout) }
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }
                    if rep.status == "done" {
                        HStack(spacing: 8) {
                            TextField("Ask a follow-up and keep researching from this report…", text: $r.followUp).textFieldStyle(.plain).glassField()
                                .onSubmit { rm.start(model, followingUp: rep.id) }
                            Button("Continue") { rm.start(model, followingUp: rep.id) }.buttonStyle(GlassButtonStyle()).disabled(r.followUp.count < 3)
                        }
                    }
                }
            }
        } else {
            WorkspaceCard { Text("Pick a model and ask a question. Research runs on your Mac: the model plans searches, reads public web pages (never your local network), and writes a report with sources. Only short search queries go to DuckDuckGo.").foregroundStyle(.secondary) }
        }
    }
}
