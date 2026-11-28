import SwiftUI
import UniformTypeIdentifiers
import JarvisCore

/// Crew: one boss agent splits a job, small worker agents do the pieces, and the boss assembles the answer.
/// Layout: left, the Crew chats history (kept apart from the main Chats) and the mode; middle, the job composer
/// pinned at the top (Start is always visible) with the live run below it, like a chat.
/// Modes: Crew (boss + workers), Group chat (several models talking; was a Workspace tab) and Coding (was its own screen).
struct CrewView: View {
    @Environment(AppModel.self) private var model
    @State private var dropTargeted = false

    var body: some View {
        let crew = model.crew
        HStack(spacing: 0) {
            CrewHistoryColumn().frame(width: 232)
            Rectangle().fill(Theme.hairline).frame(width: 1)
            Group {
                switch crew.mode {
                case .crew: CrewMain()
                case .group: GroupChatTab().padding(.top, 14)
                case .coding: CodingScreen()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .overlay { if dropTargeted { DropOverlay() } }
        .onDrop(of: [UTType.fileURL], isTargeted: $dropTargeted) { providers in
            guard crew.mode == .crew, !crew.isRunning else { return false }
            crew.viewing = nil
            for p in providers where p.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                p.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                    var url: URL?
                    if let d = item as? Data { url = URL(dataRepresentation: d, relativeTo: nil) } else if let u = item as? URL { url = u }
                    if let url { Task { @MainActor in crew.addFiles([url]) } }
                }
            }
            return true
        }
        .task(id: crew.mode) {                                      // keep the memory meter live while the crew composer is visible
            guard crew.mode == .crew else { return }
            while !Task.isCancelled { if !model.windowIdle { await crew.refreshResources() }; try? await Task.sleep(nanoseconds: 3_000_000_000) }
        }
        .onAppear { crew.attach(model); crew.schedulePreview() }
        .onDisappear { crew.releaseIdleBrowsers() }                    // lightweight: agents' web views are freed when the screen is left between runs
        .onChange(of: crew.bossRef) { _, _ in crew.schedulePreview() }
        .onChange(of: crew.workerRefs) { _, _ in crew.schedulePreview() }
        .onChange(of: crew.preference) { _, _ in crew.schedulePreview() }
    }
}

// MARK: - Left column: mode + Crew chats

private struct CrewHistoryColumn: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        @Bindable var crew = model.crew
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Crew").font(.title2.weight(.semibold))
                Spacer()
                if crew.mode != .coding {
                    Button { crew.startNew() } label: { Image(systemName: "square.and.pencil") }
                        .buttonStyle(GlassButtonStyle()).help(crew.mode == .group ? "New group chat" : "New crew run")
                        .disabled(crew.mode == .group && crew.group.running)
                }
            }
            Picker("", selection: $crew.mode) {
                ForEach(CrewScreenMode.allCases) { m in Text(m.short).tag(m) }
            }
            .pickerStyle(.segmented).labelsHidden()
            Text(subtitle(crew.mode)).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)

            Text("CREW CHATS").font(.caption2.weight(.semibold)).tracking(0.6).foregroundStyle(.secondary).padding(.top, 6)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    ForEach(crew.history) { h in CrewHistoryRow(item: h) }
                    if crew.history.isEmpty {
                        Text("Crew runs and group chats are kept here, apart from your other chats.")
                            .font(.caption).foregroundStyle(.tertiary).padding(.vertical, 6)
                    }
                }
            }
            .scrollIndicators(.hidden)
        }
        .padding(.horizontal, 14).padding(.top, 10).padding(.bottom, 12)
    }

    private func subtitle(_ m: CrewScreenMode) -> String {
        switch m {
        case .crew: "A boss splits the job; small workers read and report."
        case .group: "Several models (each with a persona if you like) talk it through."
        case .coding: "Coding agents, each in its own git worktree. Review, then apply."
        }
    }
}

private struct CrewHistoryRow: View {
    @Environment(AppModel.self) private var model
    let item: CrewRunSummary

    var body: some View {
        let crew = model.crew
        let live = item.id == crew.currentRunID && crew.isRunning
        let selected = item.kind == .crew ? (crew.mode == .crew && (crew.viewing?.id == item.id || (crew.viewing == nil && crew.currentRunID == item.id)))
                                          : (crew.mode == .group && crew.group.recordID == item.id)
        Button { crew.openHistory(item) } label: {
            HStack(spacing: 8) {
                Image(systemName: item.kind == .crew ? "person.3.sequence" : "bubble.left.and.bubble.right")
                    .font(.caption).foregroundStyle(.secondary).frame(width: 18)
                VStack(alignment: .leading, spacing: 1) {
                    Text(item.title).lineLimit(1)
                    Text(live ? "Working…" : (item.failed ? "Stopped · " : "") + item.updatedAt.formatted(.relative(presentation: .named)))
                        .font(.caption2).foregroundStyle(live ? Theme.accent : Color.secondary).lineLimit(1)
                }
                Spacer(minLength: 0)
                if live { ProgressView().controlSize(.mini) }
            }
            .padding(.horizontal, 8).padding(.vertical, 6)
            .background(Color.white.opacity(selected ? 0.10 : 0), in: RoundedRectangle(cornerRadius: 9, style: .continuous))
            .hoverFill(cornerRadius: 9, strength: selected ? 0 : 0.05)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .contextMenu {
            Button("Delete", role: .destructive) { crew.deleteHistory(item.id) }.disabled(live)
        }
    }
}

// MARK: - Middle: composer on top, the run below

private struct CrewMain: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let crew = model.crew
        if let past = crew.viewing {
            CrewPastRun(record: past)
        } else {
            VStack(spacing: 0) {
                CrewComposer().padding(.horizontal, 18).padding(.top, 14).padding(.bottom, 8)
                CrewStage()                                           // live run, or the empty state with "How the crew works"
            }
        }
    }
}

/// The job, files and models in a compact card. It never scrolls away, so Start is always visible.
private struct CrewComposer: View {
    @Environment(AppModel.self) private var model
    @AppStorage("crewSettingsOpen") private var settingsOpen = false
    @State private var showHelp = false

    var body: some View {
        @Bindable var crew = model.crew
        VStack(alignment: .leading, spacing: 10) {
            ZStack(alignment: .topLeading) {
                TextEditor(text: $crew.task).font(.system(size: 13.5)).scrollContentBackground(.hidden)
                    .frame(minHeight: 54, maxHeight: 120).fixedSize(horizontal: false, vertical: true)
                if crew.task.isEmpty {
                    Text("Give the boss a job, e.g. Read these PDFs and tell me how they differ.").font(.system(size: 13.5)).foregroundStyle(.tertiary)
                        .padding(.horizontal, 5).padding(.vertical, 1).allowsHitTesting(false)
                }
            }
            .disabled(crew.isRunning)

            if !crew.files.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) { ForEach(crew.files) { CrewFileChip(file: $0) } }
                }
            }

            HStack(spacing: 10) {
                Button { crew.pickFiles() } label: { Label("Files", systemImage: "paperclip") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).disabled(crew.isRunning || crew.files.count >= 12)
                    .help("Add PDFs, images or documents (or drop them anywhere here)")
                Divider().frame(height: 16)
                HStack(spacing: 4) { Image(systemName: "crown").foregroundStyle(.secondary); CrewModelMenu(selection: $crew.bossRef, autoLabel: nil) }
                    .help("The boss model").disabled(crew.isRunning)
                HStack(spacing: 4) { Image(systemName: "person.3").foregroundStyle(.secondary); CrewWorkerPicker() }
                    .help("The worker models")
                Spacer(minLength: 0)
            }
            .font(.callout)

            HStack(spacing: 10) {
                Button { withAnimation(Theme.snappy) { settingsOpen.toggle() } } label: {
                    Label("Settings", systemImage: settingsOpen ? "chevron.up" : "chevron.down").font(.callout)
                }
                .buttonStyle(.plain).foregroundStyle(.secondary).help("Memory, review and how the work is split")
                Button { showHelp.toggle() } label: { Image(systemName: "questionmark.circle") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).help("How the crew works")
                    .popover(isPresented: $showHelp, arrowEdge: .bottom) { CrewHowItWorks(compact: true).padding(16).frame(width: 420) }
                status
                Spacer(minLength: 6)
                actions
            }

            if settingsOpen {
                ScrollView {
                    CrewSettingsPanel().padding(.top, 2)
                }
                .frame(maxHeight: 300)
                .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
        .padding(14)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }

    @ViewBuilder private var status: some View {
        let crew = model.crew
        if crew.filesReading { Label("Reading your files…", systemImage: "hourglass").font(.caption).foregroundStyle(.secondary).lineLimit(1) }
        else if crew.bossRef == nil { Text("Pick a boss model first.").font(.caption).foregroundStyle(.secondary).lineLimit(1) }
        else if let p = crew.preview?.plan, !p.feasible, !crew.isRunning {
            Label("Won't fit in memory right now (see Settings)", systemImage: "exclamationmark.triangle").font(.caption).foregroundStyle(.orange).lineLimit(1)
        }
    }

    @ViewBuilder private var actions: some View {
        let crew = model.crew
        if crew.isRunning {
            Button { crew.cancel() } label: { Label("Stop", systemImage: "stop.fill") }.buttonStyle(GlassButtonStyle())
        } else {
            if crew.phase == .finished {
                Button { crew.reset(keepSetup: true) } label: { Text("Clear results") }.buttonStyle(GlassButtonStyle())
            }
            Button { crew.start() } label: { Label(crew.phase == .finished ? "Run again" : "Start the crew", systemImage: "play.fill") }
                .buttonStyle(GlassButtonStyle(prominent: true))
                .disabled(!crew.canStart || (crew.preview.map { !$0.plan.feasible } ?? false))
                .keyboardShortcut(.return, modifiers: .command).help("Start (⌘Return)")
        }
    }
}

/// The options that used to fill the left column: memory preference, review, the split preview and the live memory meter.
private struct CrewSettingsPanel: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        @Bindable var crew = model.crew
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 14) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("MEMORY").font(.caption2.weight(.semibold)).foregroundStyle(.secondary).tracking(0.6)
                    DropdownPicker(options: CrewPreference.allCases.map { SettingOption(value: $0, title: $0.title, subtitle: $0.summary) },
                                   selection: $crew.preference, minWidth: 200, menuWidth: 340)
                        .disabled(crew.isRunning)
                    Toggle("The boss reviews the reports", isOn: $crew.review).disabled(crew.isRunning)
                    Text("Before writing the final answer the boss checks each report against its job, sends weak ones back once, and can add workers for anything missing.")
                        .font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Text(crew.workerRefs.isEmpty ? "Workers use the smallest installed model that can do the job (scans and pictures go as images to a model that can see them, as recognised text to others). You can pick a model for a single file in its chip."
                         : crew.workerRefs.count == 1 ? "Every worker uses this model unless you pick a different one for a file."
                         : "All \(crew.workerRefs.count) models are put to work. Long files are cut into parts so each one gets a share; faster, smaller models read more.")
                        .font(.caption2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                VStack(alignment: .leading, spacing: 8) {
                    CrewPlanCard(plan: crew.isRunning ? crew.plan : (crew.preview?.plan ?? crew.plan), error: crew.previewError)
                    MemoryMeter()
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            CrewLayoutCard(layout: crew.isRunning ? nil : crew.preview?.layout)
            if !crew.files.isEmpty {
                Text("FILES").font(.caption2.weight(.semibold)).foregroundStyle(.secondary).tracking(0.6)
                VStack(spacing: 6) { ForEach(crew.files) { CrewFileRow(file: $0) } }
            }
        }
    }
}

/// One attached file as a small chip: state, per-file worker model, remove.
private struct CrewFileChip: View {
    @Environment(AppModel.self) private var model
    let file: CrewModel.InputFile
    var body: some View {
        let crew = model.crew
        HStack(spacing: 6) {
            Image(systemName: file.kind == "image" ? "photo" : "doc.text").font(.caption).foregroundStyle(.secondary)
            Text(file.name).font(.caption).lineLimit(1).truncationMode(.middle).frame(maxWidth: 160)
            switch file.state {
            case .reading: ProgressView().controlSize(.mini)
            case .failed(let m): Image(systemName: "exclamationmark.triangle.fill").font(.caption2).foregroundStyle(.orange).help(m)
            case .ready:
                if !crew.isRunning {
                    Menu {
                        Button("Automatic") { crew.setWorkerModel(file.id, nil) }
                        Divider()
                        ForEach(model.chatModels) { m in Button(AppModel.shortModelName(m.modelID ?? "")) { crew.setWorkerModel(file.id, "\(m.endpoint)|\(m.modelID ?? "")") } }
                    } label: { Image(systemName: file.workerModel == nil ? "person.crop.circle" : "person.crop.circle.badge.checkmark").font(.caption).foregroundStyle(file.workerModel == nil ? Color.secondary : Theme.accent) }
                    .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                    .help(file.workerModel.map { "Worker model: \(crewModelName($0))" } ?? "Worker model: automatic")
                }
            }
            if !crew.isRunning {
                Button { crew.removeFile(file.id) } label: { Image(systemName: "xmark").font(.system(size: 9, weight: .bold)).foregroundStyle(.secondary) }.buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 9).padding(.vertical, 5)
        .background(Color.white.opacity(0.07), in: Capsule())
        .overlay(Capsule().strokeBorder(Theme.hairline))
    }
}

// MARK: - A past run (read-only)

private struct CrewPastRun: View {
    @Environment(AppModel.self) private var model
    let record: CrewRunRecord

    var body: some View {
        let crew = model.crew
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: record.error == nil ? (record.finished ? "checkmark.circle.fill" : "clock") : "exclamationmark.triangle.fill")
                    .foregroundStyle(record.error == nil ? (record.finished ? Color.green : Color.secondary) : .orange)
                VStack(alignment: .leading, spacing: 1) {
                    Text(record.title).font(.headline).lineLimit(1)
                    Text(record.createdAt.formatted(date: .abbreviated, time: .shortened) + (record.boss.map { " · boss " + AppModel.shortModelName(crewModelName($0)) } ?? ""))
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
                if !record.finalText.isEmpty {
                    Button { crew.continueInChat(record) } label: { Label("Keep going in chat", systemImage: "bubble.left.and.bubble.right") }.buttonStyle(GlassButtonStyle())
                }
                Button { crew.runAgain(record) } label: { Label("Run again", systemImage: "arrow.clockwise") }
                    .buttonStyle(GlassButtonStyle()).disabled(crew.isRunning).help("Puts this job and its models back in the composer")
                Button { crew.startNew() } label: { Label("New run", systemImage: "square.and.pencil") }.buttonStyle(GlassButtonStyle(prominent: true))
            }
            .padding(.horizontal, 18).padding(.vertical, 12)
            Rectangle().fill(Theme.hairline).frame(height: 1)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    CrewJobBubble(task: record.task, files: record.files)
                    if let e = record.error { ErrorStrip(text: e) }
                    if !record.finalText.isEmpty {
                        VStack(alignment: .leading, spacing: 10) {
                            Label("Final answer from the boss", systemImage: "checkmark.seal.fill").font(.headline).foregroundStyle(Theme.accent)
                            RichText(key: "crew-past-\(record.id)", markdown: record.finalText)
                            Button { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(record.finalText, forType: .string) } label: { Label("Copy", systemImage: "doc.on.doc") }
                                .buttonStyle(GlassButtonStyle())
                        }
                        .padding(16).liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous), tint: Theme.accent.opacity(0.10))
                    } else if !record.finished {
                        Text("This run didn't finish (the app was closed or it was stopped before the boss wrote an answer).").foregroundStyle(.secondary)
                    }
                    ForEach(Array(record.reports.enumerated()), id: \.offset) { _, r in
                        DisclosureGroup {
                            if r.text.isEmpty { Text("No report.").foregroundStyle(.secondary).padding(.top, 6) }
                            else { RichText(key: "crew-past-\(record.id)-\(r.title)", markdown: r.text).padding(.top, 6) }
                        } label: {
                            HStack(spacing: 6) {
                                Text(r.title).font(.callout.weight(.medium))
                                Text(AppModel.shortModelName(crewModelName(r.model)) + " · " + r.state).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                        .padding(12).background(Color.white.opacity(0.04), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }
                    if !record.activity.isEmpty {
                        DisclosureGroup {
                            VStack(alignment: .leading, spacing: 4) {
                                ForEach(Array(record.activity.enumerated()), id: \.offset) { _, line in
                                    Text(line).font(.caption).foregroundStyle(.secondary).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                                }
                            }.padding(.top, 6)
                        } label: { Label("Team activity", systemImage: "bubble.left.and.text.bubble.right").font(.callout.weight(.medium)) }
                        .padding(12).background(Color.white.opacity(0.04), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    }
                }
                .padding(18)
                .frame(maxWidth: 860, alignment: .leading)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}
