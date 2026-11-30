// SPDX-License-Identifier: Apache-2.0
// Coding-agent panes, adapted from Dodaios's agentic IDE (dodaios/agentic_ide, dodaios/workspace/agents.py). Rewritten in SwiftUI.
import SwiftUI
import AppKit
import JarvisCore

/// Several coding agents side by side, each in its own git worktree. Changes reach your project only after review (Apply), or as a commit / PR.
struct CodingScreen: View {
    @Environment(AppModel.self) private var model
    @State private var panes: [CodingPane] = []
    @State private var agents: CodingAgents?
    @State private var focused: String?
    @State private var showNew = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Coding").font(.largeTitle.bold())
                Spacer()
                Button { showNew = true } label: { Label("New pane", systemImage: "plus") }.buttonStyle(GlassButtonStyle())
            }
            .padding(.horizontal, 28)
            Text("Each agent works in its own copy of your project (a git worktree on its own branch). Review the diff, then Apply it to your files, commit, or open a pull request.")
                .font(.callout).foregroundStyle(.secondary).padding(.horizontal, 28)
            if let error { SettingStatus(text: error, kind: .bad).padding(.horizontal, 28) }
            if panes.isEmpty {
                ContentUnavailableView { Label("No coding panes", systemImage: "rectangle.split.2x1") } description: {
                    Text("Open a pane, pick a project folder and an agent. Installed: " + ((agents?.agents.filter(\.installed).map(\.label).joined(separator: ", ")).flatMap { $0.isEmpty ? nil : $0 } ?? "the built-in \(AppName.current) agent"))
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                HSplitView {
                    paneGrid.frame(minWidth: 420)
                    if let f = focused, let p = panes.first(where: { $0.id == f }) {
                        ReviewPanel(pane: p, onChanged: { await refresh() }).frame(minWidth: 360, idealWidth: 460)
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 12)
            }
        }
        .padding(.top, 8)
        .task { await refresh() }
        .sheet(isPresented: $showNew) { NewPaneSheet(agents: agents) { p in panes.append(p); focused = p.id } }
    }

    private var paneGrid: some View {
        let cols = panes.count <= 1 ? 1 : 2
        return ScrollView {
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: cols), spacing: 10) {
                ForEach(panes) { p in
                    PaneView(pane: p, focused: focused == p.id, onFocus: { focused = p.id }, onClose: { await refresh() })
                        .frame(height: panes.count <= 2 ? 520 : 340)
                }
            }
        }
    }

    private func refresh() async {
        do {
            agents = try await model.bridge?.codingAgents()
            panes = try await model.bridge?.codingPanes() ?? []
            if focused == nil || !panes.contains(where: { $0.id == focused }) { focused = panes.first?.id }
            error = nil
        } catch { self.error = error.localizedDescription }
    }
}

/// One live terminal pane: the agent's output as it works, and a prompt box.
private struct PaneView: View {
    @Environment(AppModel.self) private var model
    let pane: CodingPane
    let focused: Bool
    let onFocus: () -> Void
    let onClose: () async -> Void
    @State private var lines: [PaneLine] = []
    @State private var state = "idle"
    @State private var prompt = ""
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Circle().fill(state == "running" ? Color.green : state == "error" ? .red : .secondary).frame(width: 8, height: 8)
                Text(pane.label).font(.headline)
                Text(pane.model.isEmpty ? "own model" : ModelRefs.label(pane.model)).font(.caption).foregroundStyle(.secondary)
                Spacer()
                Text(URL(fileURLWithPath: pane.project).lastPathComponent).font(.caption).foregroundStyle(.secondary)
                if state == "running" { Button("Stop") { Task { _ = try? await model.bridge?.stopPane(pane.id) } }.buttonStyle(.link) }
                Menu {
                    Button("Close (keep branch)") { close(deleteBranch: false) }
                    Button("Close and delete branch", role: .destructive) { close(deleteBranch: true) }
                } label: { Image(systemName: "ellipsis.circle") }.menuStyle(.borderlessButton).fixedSize()
            }
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(lines) { l in
                            Text(l.text).font(.system(.caption, design: .monospaced)).foregroundStyle(color(l.kind))
                                .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).id(l.seq)
                        }
                    }.padding(8)
                }
                .background(Color.black.opacity(0.35), in: RoundedRectangle(cornerRadius: 10))
                .onChange(of: lines.count) { _, _ in if let last = lines.last { proxy.scrollTo(last.seq, anchor: .bottom) } }
            }
            if let error { Text(error).font(.caption).foregroundStyle(.red) }
            HStack {
                TextField("Tell \(pane.label) what to do…", text: $prompt, axis: .vertical).lineLimit(1...4).glassField().onSubmit(send)
                Button("Send", action: send).buttonStyle(GlassButtonStyle()).disabled(prompt.trimmingCharacters(in: .whitespaces).isEmpty || state == "running")
            }
        }
        .padding(10)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 14, style: .continuous), tint: focused ? Theme.accent.opacity(0.25) : nil)
        .contentShape(Rectangle()).onTapGesture(perform: onFocus)
        .task(id: pane.id) { await poll() }
    }

    private func color(_ kind: String) -> Color {
        switch kind { case "user": Theme.accent; case "tool": .orange; case "error": .red; case "info": .secondary; default: .primary }
    }
    private func send() {
        let t = prompt.trimmingCharacters(in: .whitespacesAndNewlines); guard !t.isEmpty else { return }
        prompt = ""
        Task { do { _ = try await model.bridge?.sendToPane(pane.id, t); error = nil } catch { self.error = error.localizedDescription } }
    }
    private func close(deleteBranch: Bool) {
        Task { try? await model.bridge?.closePane(pane.id, deleteBranch: deleteBranch); await onClose() }
    }
    private func poll() async {
        var since = 0
        while !Task.isCancelled {
            if let log = try? await model.bridge?.paneLog(pane.id, since: since) {
                if !log.lines.isEmpty { lines.append(contentsOf: log.lines); since = log.lines.last!.seq; if lines.count > 3000 { lines.removeFirst(lines.count - 3000) } }
                state = log.pane.state
            }
            try? await Task.sleep(for: .milliseconds(state == "running" ? 400 : 1500))
        }
    }
}

/// Changes, diff, a simple editor, commit, Apply and pull request for the focused pane.
private struct ReviewPanel: View {
    @Environment(AppModel.self) private var model
    let pane: CodingPane
    let onChanged: () async -> Void
    @State private var status: PaneStatus?
    @State private var diff = ""
    @State private var selected: String?
    @State private var editing: PaneFileText?
    @State private var commitMessage = ""
    @State private var prTitle = ""
    @State private var confirm: Pending?
    @State private var info: String?
    @State private var error: String?

    struct Pending: Identifiable { let id: String; let title: String; let detail: String; let run: (String) async throws -> GateResult }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Review").font(.headline)
                Text(pane.branch).font(.caption.monospaced()).foregroundStyle(.secondary)
                Spacer()
                Button { Task { await load() } } label: { Image(systemName: "arrow.clockwise") }.buttonStyle(.borderless)
            }
            if let s = status {
                if s.files.isEmpty { Text("No changes yet.").font(.callout).foregroundStyle(.secondary) }
                ScrollView {
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(s.files) { f in
                            HStack {
                                Text(f.status.prefix(1).uppercased()).font(.caption.monospaced()).foregroundStyle(f.status == "deleted" ? .red : .green).frame(width: 14)
                                Text(f.path).font(.caption.monospaced()).lineLimit(1)
                                Spacer()
                                Button("Edit") { open(f.path) }.buttonStyle(.link).font(.caption).disabled(f.status == "deleted")
                            }
                            .padding(.vertical, 2).contentShape(Rectangle())
                            .background(selected == f.path ? Color.white.opacity(0.08) : .clear, in: RoundedRectangle(cornerRadius: 6))
                            .onTapGesture { selected = f.path; Task { await loadDiff(f.path) } }
                        }
                    }
                }.frame(maxHeight: 140)
                if !s.commits.isEmpty { Text("Commits on this branch: \(s.commits.count)").font(.caption).foregroundStyle(.secondary) }
            }
            DiffText(diff: diff).frame(maxHeight: .infinity)
            HStack {
                TextField("Commit message", text: $commitMessage).glassField()
                Button("Commit") { Task { await commit() } }.buttonStyle(GlassButtonStyle()).disabled(status?.files.isEmpty ?? true)
            }
            HStack {
                Button { gate("Apply changes to your project?", "The agent's changes are copied into \(pane.project) as uncommitted changes. Nothing is committed or pushed.") { id in
                    try await model.bridge!.applyPane(pane.id, approvalId: id) } } label: { Label("Apply to my files", systemImage: "square.and.arrow.down") }
                    .buttonStyle(GlassButtonStyle())
                Spacer()
                TextField("PR title", text: $prTitle).glassField().frame(width: 160)
                Button { gate("Push and open a pull request?", "Pushes branch \(pane.branch) to origin and runs gh pr create. This publishes the code to your Git host.") { id in
                    try await model.bridge!.pushPane(pane.id, approvalId: id, pullRequest: true, title: prTitle) } } label: { Label("Open PR", systemImage: "arrow.triangle.pull") }
                    .buttonStyle(GlassButtonStyle())
            }
            if let info { SettingStatus(text: info, kind: .good) }
            if let error { SettingStatus(text: error, kind: .bad) }
        }
        .padding(12)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .task(id: pane.id) { await load() }
        .sheet(item: $editing) { f in FileEditor(paneID: pane.id, file: f) { await load() } }
        .confirmationDialog(confirm?.title ?? "", isPresented: Binding(get: { confirm != nil }, set: { if !$0 { confirm = nil } }), presenting: confirm) { p in
            Button("Approve") { Task { await approve(p) } }
            Button("Cancel", role: .cancel) {}
        } message: { p in Text(p.detail) }
    }

    private func load() async {
        do { status = try await model.bridge?.paneStatus(pane.id); diff = (try await model.bridge?.paneDiff(pane.id))?.diff ?? ""; error = nil }
        catch { self.error = error.localizedDescription }
    }
    private func loadDiff(_ path: String) async { diff = (try? await model.bridge?.paneDiff(pane.id, path: path))?.diff ?? "" }
    private func open(_ path: String) { Task { do { editing = try await model.bridge?.paneFile(pane.id, path: path) } catch { self.error = error.localizedDescription } } }
    private func commit() async {
        do { status = try await model.bridge?.commitPane(pane.id, message: commitMessage); commitMessage = ""; info = "Committed on \(pane.branch)."; await load() }
        catch { self.error = error.localizedDescription }
    }
    /// Asks the bridge, which answers with an approval id; you approve here; then the action runs bound to that approval.
    private func gate(_ title: String, _ detail: String, run: @escaping (String?) async throws -> GateResult) {
        Task {
            do {
                let first = try await run(nil)
                if first.needsApproval == true, let id = first.approvalId { confirm = Pending(id: id, title: title, detail: detail, run: { try await run($0) }) }
                else { report(first) }
            } catch { self.error = error.localizedDescription }
        }
    }
    private func approve(_ p: Pending) async {
        do { try await model.bridge?.resolveApproval(p.id, approve: true); report(try await p.run(p.id)); await load() }
        catch { self.error = error.localizedDescription }
    }
    private func report(_ r: GateResult) {
        error = nil
        if r.applied == true { info = "Applied to your project. Review it in your editor and commit when ready." }
        else if let url = r.pullRequest { info = "Pull request opened: \(url)" }
        else if let b = r.pushed { info = "Pushed \(b)." }
    }
}

struct DiffText: View {
    let diff: String
    var body: some View {
        ScrollView([.vertical, .horizontal]) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(diff.split(separator: "\n", omittingEmptySubsequences: false).prefix(6000).enumerated()), id: \.offset) { _, line in
                    Text(String(line)).font(.system(.caption, design: .monospaced))
                        .foregroundStyle(line.hasPrefix("+") && !line.hasPrefix("+++") ? .green : line.hasPrefix("-") && !line.hasPrefix("---") ? .red : line.hasPrefix("@@") ? Theme.accent : .secondary)
                        .fixedSize(horizontal: true, vertical: false)
                }
            }.padding(8).textSelection(.enabled)
        }
        .background(Color.black.opacity(0.3), in: RoundedRectangle(cornerRadius: 10))
    }
}


private struct FileEditor: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let paneID: String
    let file: PaneFileText
    let onSaved: () async -> Void
    @State private var text = ""
    @State private var error: String?
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(file.path).font(.headline.monospaced())
            Text("Edits go to the agent's copy of the project, not your files.").font(.caption).foregroundStyle(.secondary)
            TextEditor(text: $text).font(.system(.body, design: .monospaced)).frame(minWidth: 640, minHeight: 420)
            if let error { Text(error).foregroundStyle(.red).font(.caption) }
            HStack { Spacer(); Button("Cancel") { dismiss() }; Button("Save") { save() }.keyboardShortcut("s").buttonStyle(GlassButtonStyle()) }
        }
        .padding(20).onAppear { text = file.content }
    }
    private func save() {
        Task { do { try await model.bridge?.savePaneFile(paneID, path: file.path, content: text); await onSaved(); dismiss() } catch { self.error = error.localizedDescription } }
    }
}

private struct NewPaneSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let agents: CodingAgents?
    let onOpen: (CodingPane) -> Void
    @State private var folder = ""
    @State private var agent = "arjun"
    @State private var localModel: String?
    @State private var error: String?
    @State private var needsGit = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("New coding pane").font(.title2.bold())
            HStack {
                TextField("Project folder", text: $folder).glassField()
                Button("Choose…") { pick() }
            }
            Picker("Agent", selection: $agent) {
                ForEach(agents?.agents ?? []) { a in Text(a.label + (a.installed ? "" : " (not installed)")).tag(a.id).disabled(!a.installed) }
            }
            let localRefs = ModelRefs.all(model).filter { ref in (agents?.models ?? []).contains { ref.ref.hasPrefix($0.key + "|") } }
            Picker("Model", selection: $localModel) {
                Text(agent == "arjun" ? "Automatic (a local model)" : "The agent's own default").tag(String?.none)
                ForEach(localRefs, id: \.ref) { r in Text(r.label + " · on this Mac").tag(String?.some(r.ref)) }
            }
            .disabled(!(agents?.agents.first { $0.id == agent }?.localModels ?? false))
            Text("Local models: OpenCode and Aider use any OpenAI-compatible server on this Mac; Codex (--oss) and Claude Code use Ollama. The built-in agent always uses a local model and the sandboxed terminal.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let error { SettingStatus(text: error, kind: .bad) }
            HStack {
                if needsGit { Button("Start Git here") { Task { do { try await model.bridge?.gitInit(folder); needsGit = false; error = nil } catch { self.error = error.localizedDescription } } } }
                Spacer()
                Button("Cancel") { dismiss() }
                Button("Open") { open() }.buttonStyle(GlassButtonStyle()).disabled(folder.isEmpty)
            }
        }
        .padding(22).frame(width: 560)
    }
    private func pick() {
        let p = NSOpenPanel(); p.canChooseDirectories = true; p.canChooseFiles = false
        if p.runModal() == .OK, let u = p.url { folder = u.path }
    }
    private func open() {
        Task {
            do { if let p = try await model.bridge?.openPane(project: folder, agent: agent, model: localModel ?? "") { onOpen(p); dismiss() } }
            catch { self.error = error.localizedDescription; needsGit = error.localizedDescription.contains("Git") }
        }
    }
}
