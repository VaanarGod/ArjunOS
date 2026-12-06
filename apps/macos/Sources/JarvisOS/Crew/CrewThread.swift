import SwiftUI
import AppKit
import JarvisCore

/// Crew page, "chat thread" design (option D, 2026-11-29): a run reads like a conversation. Your job, the boss's plan, the
/// workers' reports as cards, questions that need you, and the final answer, with the composer pinned at the bottom.
/// Crew chats open as a slide-over; the graph and agent panels (chat, browser, terminal) open in a sheet.
struct CrewThreadScreen: View {
    @Environment(AppModel.self) private var model
    @State private var historyOpen = false
    @State private var workspaceOpen = false
    @State private var teamOpen = false

    var body: some View {
        let crew = model.crew
        VStack(spacing: 0) {
            header
            ZStack(alignment: .bottom) {
                ScrollViewReader { proxy in
                    ScrollView {
                        Group {
                            if let past = crew.viewing { CrewPastThread(record: past, openWorkspace: { workspaceOpen = true }) }
                            else if crew.agents.isEmpty { CrewThreadEmpty() }
                            else { CrewLiveThread(openWorkspace: { workspaceOpen = true }) }
                        }
                        .frame(maxWidth: 880, alignment: .leading)
                        .frame(maxWidth: .infinity)
                        .padding(.horizontal, 24).padding(.top, 8).padding(.bottom, 150)
                        Color.clear.frame(height: 1).id("crew-bottom")
                    }
                    .scrollIndicators(.automatic)
                    .onChange(of: crew.finalText.isEmpty) { _, empty in if !empty { withAnimation(Theme.smooth) { proxy.scrollTo("crew-bottom", anchor: .bottom) } } }
                }
                if crew.viewing == nil {
                    CrewThreadComposer()
                        .frame(maxWidth: 880).padding(.horizontal, 24).padding(.bottom, 14)
                }
            }
        }
        .overlay(alignment: .topLeading) {
            if historyOpen {
                ZStack(alignment: .topLeading) {
                    Color.black.opacity(0.25).ignoresSafeArea().onTapGesture { withAnimation(Theme.snappy) { historyOpen = false } }
                    CrewHistoryColumn()
                        .frame(width: 280).frame(maxHeight: .infinity, alignment: .top)
                        .liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                        .padding(10)
                        .onChange(of: crew.viewing?.id) { _, _ in withAnimation(Theme.snappy) { historyOpen = false } }
                }
                .transition(.move(edge: .leading).combined(with: .opacity))
            }
        }
        .sheet(isPresented: $workspaceOpen) { CrewWorkspaceSheet() }
        .sheet(isPresented: $teamOpen) { CrewTeamSheet() }
    }

    private var header: some View {
        let crew = model.crew
        return HStack(spacing: 12) {
            Button { withAnimation(Theme.snappy) { historyOpen.toggle() } } label: { Label("Crew chats", systemImage: "sidebar.left") }
                .buttonStyle(GlassButtonStyle()).help("Your crew runs")
            Text(title).font(.headline).lineLimit(1)
            statusLabel
            Spacer(minLength: 8)
            if crew.viewing == nil && !crew.agents.isEmpty {
                Button { workspaceOpen = true } label: { Label("Graph & panels", systemImage: "point.3.connected.trianglepath.dotted") }
                    .buttonStyle(GlassButtonStyle()).help("The team graph and each agent's chat, browser and terminal")
            }
            Button { teamOpen = true } label: { Label("Team", systemImage: "person.2.crop.square.stack") }
                .buttonStyle(GlassButtonStyle()).help("Your saved agents (roles the boss can give work to), outputs, routines, past-chat search and import")
            Button { crew.startNew() } label: { Label("New run", systemImage: "square.and.pencil") }
                .buttonStyle(GlassButtonStyle()).help("Start a fresh crew run")
        }
        .padding(.leading, 18).padding(.trailing, 150).padding(.top, 12).padding(.bottom, 8)   // room for the Doc/Browser buttons
    }

    private var title: String {
        let crew = model.crew
        if let v = crew.viewing { return v.title }
        if crew.agents.isEmpty { return "Crew" }
        return CrewRunRecord.title(for: crew.task, fallback: "Crew run")
    }

    @ViewBuilder private var statusLabel: some View {
        let crew = model.crew
        if let v = crew.viewing {
            Text(v.error != nil ? "Stopped" : (v.finished ? "Finished" : "Didn't finish")).font(.callout).foregroundStyle(v.error != nil ? Color.orange : (v.finished ? Color.green : Color.secondary))
        } else if crew.isRunning {
            HStack(spacing: 6) { ProgressView().controlSize(.mini); Text("Working").font(.callout).foregroundStyle(Theme.accent) }
        } else if crew.phase == .finished {
            Text(crew.error == nil ? "Finished" : "Stopped").font(.callout).foregroundStyle(crew.error == nil ? Color.green : Color.orange)
        }
    }
}

// MARK: - Messages

/// One message row: an avatar on the left, a name line, then the content.
struct CrewThreadMessage<Content: View>: View {
    let symbol: String
    let name: String
    var detail: String? = nil
    var tint: Color = .secondary
    @ViewBuilder var content: Content

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: symbol).font(.system(size: 13, weight: .semibold)).foregroundStyle(tint)
                .frame(width: 30, height: 30).background(tint.opacity(0.18), in: Circle())
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Text(name).font(.callout.weight(.semibold))
                    if let detail { Text(detail).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                }
                content
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// A worker's report as a card in the thread: state, model, progress, and the report itself behind "Show report".
struct CrewReportCard: View {
    let key: String
    let title: String
    let modelName: String
    let state: String
    let stateLabel: String
    let text: String
    var progress: Double? = nil
    var onOpen: (() -> Void)? = nil
    @State private var open = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Circle().fill(color).frame(width: 8, height: 8)
                Text(title).font(.callout.weight(.medium)).lineLimit(1)
                Text(modelName).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                Text(stateLabel).font(.caption).foregroundStyle(state == "waiting_user" || state == "failed" ? Color.orange : Color.secondary)
                Spacer(minLength: 6)
                if let onOpen {
                    Button { onOpen() } label: { Image(systemName: "rectangle.split.2x1") }.buttonStyle(.plain).foregroundStyle(.secondary).help("Open this agent's panel (chat, browser, terminal)")
                }
                if !text.isEmpty {
                    Button { withAnimation(Theme.snappy) { open.toggle() } } label: {
                        Text(open ? "Hide report" : "Show report").font(.caption.weight(.medium))
                    }.buttonStyle(.plain).foregroundStyle(Theme.accent)
                }
            }
            if let progress, state == "working" { ProgressView(value: progress).controlSize(.mini) }
            if open && !text.isEmpty {
                RichText(key: key, markdown: text).padding(.top, 2)
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Theme.hairline))
    }

    private var color: Color {
        switch state {
        case "done": .green
        case "working": Theme.accent
        case "waiting_user", "failed": .orange
        default: .secondary
        }
    }
}

/// The boss's final answer as a message, with its actions underneath.
struct CrewAnswerMessage: View {
    let key: String
    let text: String
    let onContinue: () -> Void
    var reports: String? = nil

    var body: some View {
        CrewThreadMessage(symbol: "crown.fill", name: "Boss", detail: "final answer", tint: .yellow) {
            VStack(alignment: .leading, spacing: 10) {
                RichText(key: key, markdown: text)
                HStack(spacing: 8) {
                    Button { onContinue() } label: { Label("Keep going in chat", systemImage: "bubble.left.and.bubble.right") }.buttonStyle(GlassButtonStyle(prominent: true))
                    Button { copy(text) } label: { Label("Copy", systemImage: "doc.on.doc") }.buttonStyle(GlassButtonStyle())
                    if let reports, !reports.isEmpty {
                        Button { copy(reports) } label: { Label("Copy all reports", systemImage: "doc.on.doc.fill") }.buttonStyle(GlassButtonStyle())
                    }
                }
            }
            .padding(16)
            .liquidGlass(in: RoundedRectangle(cornerRadius: 16, style: .continuous), tint: Theme.accent.opacity(0.08))
        }
    }
    private func copy(_ s: String) { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(s, forType: .string) }
}

/// The team's activity log, folded into one line until opened.
struct CrewActivityFold: View {
    let lines: [String]
    @State private var open = false
    var body: some View {
        if !lines.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Button { withAnimation(Theme.snappy) { open.toggle() } } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "chevron.right").font(.caption2.weight(.semibold)).rotationEffect(.degrees(open ? 90 : 0))
                        Text("Team activity · \(lines.count)").font(.caption)
                    }.foregroundStyle(.secondary).contentShape(Rectangle())
                }.buttonStyle(.plain)
                if open {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(Array(lines.suffix(80).enumerated()), id: \.offset) { _, l in
                            Text(l).font(.caption).foregroundStyle(.secondary).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                        }
                    }.padding(.leading, 18)
                }
            }
            .padding(.leading, 42)
        }
    }
}

// MARK: - Live run

private struct CrewLiveThread: View {
    @Environment(AppModel.self) private var model
    let openWorkspace: () -> Void

    var body: some View {
        let crew = model.crew
        let boss = crew.agents.first { $0.isBoss }
        let workers = crew.agents.filter { !$0.isBoss }
        LazyVStack(alignment: .leading, spacing: 18) {
            CrewJobBubble(task: crew.task, files: crew.files.map(\.name))

            CrewThreadMessage(symbol: "crown.fill", name: "Boss", detail: boss.map { AppModel.shortModelName(crewModelName($0.model)) }, tint: .yellow) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(planLine(workers: workers.count)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    if let b = boss, !b.detail.isEmpty, crew.isRunning {
                        Text(b.detail).font(.caption).foregroundStyle(.tertiary).lineLimit(2)
                    }
                }
            }

            if let e = crew.error { ErrorStrip(text: e) }
            ApprovalBanner()
            ForEach(crew.needsUser) { NeedsYouCard(item: $0).padding(.leading, 42) }

            if !workers.isEmpty {
                CrewThreadMessage(symbol: "person.2.fill", name: "Workers", detail: "\(workers.filter { $0.state == "done" }.count) of \(workers.count) done", tint: Theme.accent) {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(workers) { w in
                            CrewReportCard(key: "crew-live-\(w.id)", title: w.title, modelName: AppModel.shortModelName(crewModelName(w.model)),
                                           state: w.state, stateLabel: w.stateLabel, text: w.report.isEmpty ? w.message.content : w.report,
                                           progress: w.progress, onOpen: { crew.openPanel(w.id, .chat); openWorkspace() })
                        }
                    }
                }
            }

            if !crew.finalText.isEmpty {
                CrewAnswerMessage(key: "crew-final", text: crew.finalText, onContinue: { crew.continueInChat() }, reports: crew.contextText)
            } else if crew.isRunning {
                HStack(spacing: 8) { ProgressView().controlSize(.small); Text("The boss writes the answer when the reports are in.").font(.callout).foregroundStyle(.secondary) }
                    .padding(.leading, 42)
            }

            CrewActivityFold(lines: crew.timeline.map(\.text))
        }
    }

    private func planLine(workers: Int) -> String {
        let crew = model.crew
        var s = workers == 0 ? "Reading the job and planning who does what…" : "I split the job between \(workers) worker\(workers == 1 ? "" : "s")."
        if !crew.files.isEmpty { s += " \(crew.files.count) file\(crew.files.count == 1 ? "" : "s") to read." }
        if let p = crew.plan, let m = CrewMode(rawValue: p.mode ?? "") { s += " Memory plan: \(m.title.lowercased())." }
        if crew.review { s += " I'll review each report before answering." }
        return s
    }
}

// MARK: - A past run

private struct CrewPastThread: View {
    @Environment(AppModel.self) private var model
    let record: CrewRunRecord
    let openWorkspace: () -> Void

    var body: some View {
        let crew = model.crew
        LazyVStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 8) {
                Text(record.createdAt.formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button { crew.runAgain(record) } label: { Label("Run again", systemImage: "arrow.clockwise") }
                    .buttonStyle(GlassButtonStyle()).disabled(crew.isRunning).help("Puts this job and its models back in the composer")
            }
            CrewJobBubble(task: record.task, files: record.files)
            CrewThreadMessage(symbol: "crown.fill", name: "Boss", detail: record.boss.map { AppModel.shortModelName(crewModelName($0)) }, tint: .yellow) {
                Text(record.reports.isEmpty ? "No workers were started." : "I split the job between \(record.reports.count) worker\(record.reports.count == 1 ? "" : "s").")
                    .foregroundStyle(.secondary)
            }
            if let e = record.error { ErrorStrip(text: e) }
            if !record.reports.isEmpty {
                CrewThreadMessage(symbol: "person.2.fill", name: "Workers", tint: Theme.accent) {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(Array(record.reports.enumerated()), id: \.offset) { i, r in
                            CrewReportCard(key: "crew-past-\(record.id)-\(i)", title: r.title, modelName: AppModel.shortModelName(crewModelName(r.model)),
                                           state: r.state, stateLabel: r.state.capitalized, text: r.text)
                        }
                    }
                }
            }
            if !record.finalText.isEmpty {
                CrewAnswerMessage(key: "crew-past-\(record.id)", text: record.finalText, onContinue: { crew.continueInChat(record) })
            } else if !record.finished {
                Text("This run didn't finish (the app was closed or it was stopped before the boss wrote an answer).").foregroundStyle(.secondary).padding(.leading, 42)
            }
            CrewActivityFold(lines: record.activity)
        }
    }
}

// MARK: - Empty state

private struct CrewThreadEmpty: View {
    @Environment(AppModel.self) private var model
    private let examples = ["Read these PDFs and tell me how they differ", "Give me feedback on this proposal", "Summarise every file in this folder"]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Spacer(minLength: 80)
            Label("Give the boss a job", systemImage: "person.3.sequence").font(.title2.weight(.semibold))
            Text("The boss splits it up, small workers read and report, and the boss writes one answer. Everything shows up here like a chat.")
                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                ForEach(examples, id: \.self) { e in
                    Button { model.crew.task = e } label: { Text(e).font(.callout).padding(.horizontal, 12).padding(.vertical, 6) }
                        .buttonStyle(.plain)
                        .background(Color.white.opacity(0.06), in: Capsule()).overlay(Capsule().strokeBorder(Theme.hairline))
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - Composer

/// The job box pinned at the bottom: files, the job, boss and worker models, a settings popover, help, and Start / Stop.
private struct CrewThreadComposer: View {
    @Environment(AppModel.self) private var model
    @State private var settingsOpen = false
    @State private var helpOpen = false

    var body: some View {
        @Bindable var crew = model.crew
        VStack(alignment: .leading, spacing: 8) {
            if !crew.files.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) { ForEach(crew.files) { CrewFileChip(file: $0) } }
                }
            }
            TextField("Describe a job for the crew, e.g. Read these PDFs and tell me how they differ…", text: $crew.task, axis: .vertical)
                .textFieldStyle(.plain).font(.system(size: 14)).lineLimit(1...6)
                .disabled(crew.isRunning)
                .onSubmit { if crew.canStart { crew.start() } }
            HStack(spacing: 10) {
                Button { crew.pickFiles() } label: { Image(systemName: "paperclip") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).disabled(crew.isRunning || crew.files.count >= 12)
                    .help("Add PDFs, images or documents (or drop them on the page)")
                HStack(spacing: 4) { Image(systemName: "crown").foregroundStyle(.secondary); CrewModelMenu(selection: $crew.bossRef, autoLabel: nil) }
                    .help("The boss model").disabled(crew.isRunning)
                HStack(spacing: 4) { Image(systemName: "person.3").foregroundStyle(.secondary); CrewWorkerPicker() }
                    .help("The worker models")
                Button { settingsOpen.toggle() } label: { Image(systemName: "gearshape") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).help("Memory, review and how the work is split")
                    .popover(isPresented: $settingsOpen, arrowEdge: .top) {
                        ScrollView { CrewSettingsPanel().padding(16) }.frame(width: 620).frame(maxHeight: 520)
                    }
                Button { helpOpen.toggle() } label: { Image(systemName: "questionmark.circle") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).help("How the crew works")
                    .popover(isPresented: $helpOpen, arrowEdge: .top) { CrewHowItWorks(compact: true).padding(16).frame(width: 420) }
                status
                Spacer(minLength: 6)
                actions
            }
            .font(.callout)
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    @ViewBuilder private var status: some View {
        let crew = model.crew
        if crew.filesReading { Label("Reading files…", systemImage: "hourglass").font(.caption).foregroundStyle(.secondary).lineLimit(1) }
        else if crew.bossRef == nil { Text("Pick a boss model.").font(.caption).foregroundStyle(.secondary).lineLimit(1) }
        else if let p = crew.preview?.plan, !p.feasible, !crew.isRunning {
            Label("Won't fit in memory (see ⚙)", systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange).lineLimit(1)
        }
    }

    @ViewBuilder private var actions: some View {
        let crew = model.crew
        if crew.isRunning {
            Button { crew.cancel() } label: { Label("Stop", systemImage: "stop.fill") }.buttonStyle(GlassButtonStyle())
        } else {
            Button { crew.start() } label: { Label(crew.phase == .finished ? "Run again" : "Start", systemImage: "play.fill") }
                .buttonStyle(GlassButtonStyle(prominent: true))
                .disabled(!crew.canStart || (crew.preview.map { !$0.plan.feasible } ?? false))
                .keyboardShortcut(.return, modifiers: .command).help("Start (⌘Return)")
        }
    }
}

// MARK: - Graph and panels

/// The team graph and the agent panels (each agent's chat, browser, terminal), opened from the header.
private struct CrewWorkspaceSheet: View {
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("Graph & panels").font(.headline)
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            .padding(14)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    CrewGraphView()
                    CrewWorkspace()
                }.padding(14)
            }
        }
        .frame(minWidth: 980, idealWidth: 1180, minHeight: 640, idealHeight: 760)
    }
}
