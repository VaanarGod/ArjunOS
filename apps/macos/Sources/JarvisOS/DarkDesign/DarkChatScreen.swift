import SwiftUI
import UniformTypeIdentifiers
import AppKit
import JarvisCore

/// The chat in the Dark design: a 48pt title bar, document-style messages and the shared Composer.
struct DarkChatScreen: View {
    @Environment(AppModel.self) private var model
    @Environment(DarkUIState.self) private var ui
    @State private var draft = ""
    @FocusState private var focused: Bool
    @State private var dropTargeted = false
    @State private var pasteMonitor = PasteMonitor()

    var body: some View {
        VStack(spacing: 0) {
            topBar
            ZStack(alignment: .bottom) {
                if model.current.messages.isEmpty { emptyState } else { messageList }
                VStack(spacing: 8) {
                    if let e = model.streamError { ErrorStrip(text: e).transition(.opacity) }
                    if !ui.inspectorShown { ApprovalBanner() }          // approvals live in the inspector; shown here when it is hidden
                    if model.needsSearchConsent { ConsentBanner().transition(.opacity) }
                    if let hint = model.connectionHint {
                        Label(hint, systemImage: "bolt.horizontal.circle").font(.callout).foregroundStyle(DarkPalette.muted).transition(.opacity)
                    }
                    PageChip()
                    Composer(draft: $draft, focused: $focused, onSend: send)
                }
                .animation(Theme.smooth, value: model.approvals.count)
                .animation(Theme.smooth, value: model.streamError)
                .frame(maxWidth: 760)
                .padding(.horizontal, 30).padding(.bottom, 16)
            }
        }
        .onDrop(of: [UTType.fileURL], isTargeted: $dropTargeted, perform: handleDrop)
        .overlay { if dropTargeted { DropOverlay() } }
        .onAppear { focused = true; pasteMonitor.install(model: model) }
        .onDisappear { pasteMonitor.remove() }
        .onChange(of: model.current.id) { _, _ in focused = true }
        .onChange(of: model.isStreaming) { _, now in if !now { focused = true } }
    }

    // MARK: Top bar

    private var topBar: some View {
        HStack(spacing: 8) {
            Text(model.currentIsEmpty ? "New chat" : model.current.title).font(.system(size: 13, weight: .semibold)).lineLimit(1).truncationMode(.tail)
            if model.current.temporary { Text("Temporary").font(.system(size: 11)).foregroundStyle(DarkPalette.waitingText) }
            Spacer(minLength: 12)
            ModelMenu()
                .font(.system(size: 12)).foregroundStyle(DarkPalette.pillText)
                .padding(.horizontal, 10).padding(.vertical, 2)
                .overlay(Capsule().strokeBorder(DarkPalette.border))
            DarkDocButton()
            DarkBrowserButton()
            Button { ui.inspectorOpen.toggle() } label: {
                HStack(spacing: 5) {
                    Image(systemName: "sidebar.right").font(.system(size: 11))
                    Text("Inspector ⌥⌘I")
                }
                .font(.system(size: 12)).foregroundStyle(ui.inspectorOpen ? DarkPalette.text : DarkPalette.pillText)
                .padding(.horizontal, 10).padding(.vertical, 3)
                .background(Capsule().fill(ui.inspectorOpen ? DarkPalette.itemOn : .clear))
                .overlay(Capsule().strokeBorder(DarkPalette.border))
                .contentShape(Capsule())
            }
            .buttonStyle(.plain).help(ui.inspectorShown || !ui.inspectorOpen ? "Show or hide the inspector (⌥⌘I)" : "The window is too narrow for the inspector")
        }
        .padding(.leading, 26).padding(.trailing, 16)
        .frame(height: 48)
        .overlay(alignment: .bottom) { Rectangle().fill(DarkPalette.hairline).frame(height: 1) }
    }

    // MARK: Messages

    private var messageList: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 16) {
                    ForEach(model.current.messages) { m in
                        DarkMessageRow(message: m, streaming: model.isStreaming && m.id == model.current.messages.last?.id,
                                       isLast: m.id == model.current.messages.last?.id)
                            .id(m.id)
                            .transition(.opacity)
                    }
                    Color.clear.frame(height: 160).id("bottom")
                }
                .frame(maxWidth: 760, alignment: .leading)
                .padding(.leading, 40).padding(.trailing, 30).padding(.top, 22)
                .frame(maxWidth: .infinity)
            }
            .onChange(of: model.current.messages.last?.content) { _, _ in proxy.scrollTo("bottom", anchor: .bottom) }
            .onChange(of: model.current.messages.last?.activity?.count) { _, _ in withAnimation(Theme.smooth) { proxy.scrollTo("bottom", anchor: .bottom) } }
            .onChange(of: model.current.id) { _, _ in proxy.scrollTo("bottom", anchor: .bottom) }
        }
    }

    private var emptyState: some View {
        VStack(spacing: 14) {
            Text(greeting).font(.system(size: 26, weight: .regular))
            Text(model.selectedModelShortName.map { "\(model.assistantName) is ready · \($0)" } ?? "\(model.assistantName) · no model connected yet")
                .font(.callout).foregroundStyle(DarkPalette.muted).lineLimit(1).truncationMode(.middle)
            HStack(spacing: 8) {
                ForEach(starters, id: \.0) { s in
                    Button { draft = s.2; focused = true } label: {
                        Label(s.0, systemImage: s.1).font(.system(size: 12)).foregroundStyle(DarkPalette.pillText)
                            .padding(.horizontal, 10).padding(.vertical, 5)
                            .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(DarkPalette.border))
                            .contentShape(Rectangle())
                    }.buttonStyle(.plain)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(.bottom, 160)
    }

    private var starters: [(String, String, String)] {
        [("Create a file", "doc.badge.plus", "Create a markdown file about "),
         ("Write some code", "chevron.left.forwardslash.chevron.right", "Write a JavaScript file that "),
         ("Search the web", "globe", "Search the web for ")]
    }

    private var greeting: String {
        switch Calendar.current.component(.hour, from: Date()) {
        case 5..<12: "Good morning"; case 12..<17: "Good afternoon"; case 17..<22: "Good evening"; default: "Hello"
        }
    }

    // MARK: Sending and dropping (same rules as the Classic chat)

    private func send() {
        let t = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !model.isStreaming, !model.isReadingFiles else { return }
        draft = ""
        model.send(t)
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        var accepted = false
        for p in providers where p.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
            accepted = true
            p.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                var url: URL?
                if let data = item as? Data { url = URL(dataRepresentation: data, relativeTo: nil) } else if let u = item as? URL { url = u }
                if let url { Task { @MainActor in model.addFiles([url]) } }
            }
        }
        return accepted
    }
}

/// One message, document style. Yours: muted text with a blue rule on the left. The assistant's: plain text.
struct DarkMessageRow: View {
    @Environment(AppModel.self) private var model
    let message: ChatMessage
    var streaming = false
    var isLast = false
    @State private var editing = false
    @State private var text = ""
    @State private var hovering = false

    var body: some View {
        if message.role == "user" {
            VStack(alignment: .leading, spacing: 6) {
                if let files = message.attachments, !files.isEmpty { AttachmentChips(attachments: files) }
                if editing { editor } else {
                    Text(message.content).textSelection(.enabled).foregroundStyle(DarkPalette.youText)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    HStack(spacing: 14) {
                        Button { text = message.content; editing = true } label: { Label("Edit", systemImage: "pencil").font(.caption) }
                            .buttonStyle(.plain).foregroundStyle(DarkPalette.muted).disabled(model.isStreaming)
                            .help("Edit this message and answer again from here")
                        Button { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(message.content, forType: .string) } label: {
                            Label("Copy", systemImage: "doc.on.doc").font(.caption)
                        }.buttonStyle(.plain).foregroundStyle(DarkPalette.muted)
                    }
                    .opacity(hovering ? 1 : 0.55)
                }
            }
            .onHover { hovering = $0 }
            .padding(.leading, 12)
            .overlay(alignment: .leading) { Rectangle().fill(DarkPalette.accentSoft).frame(width: 2) }
            .contextMenu {
                Button("Edit and resend") { text = message.content; editing = true }.disabled(model.isStreaming)
                Button("Copy") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(message.content, forType: .string) }
            }
        } else {
            VStack(alignment: .leading, spacing: 8) {
                if let acts = message.activity, !acts.isEmpty { DarkSteps(activities: acts) }
                if message.content.isEmpty && streaming && (message.activity ?? []).allSatisfy({ $0.status != "waiting_approval" }) {
                    TypingDots()
                } else if !message.content.isEmpty {
                    RichText(key: message.id.uuidString, markdown: message.content)
                        .font(.system(size: 13.5)).foregroundStyle(DarkPalette.answer)
                    if !streaming { MessageActions(text: message.content, speed: message.speedLabel, onRegenerate: isLast && !model.isStreaming ? { model.regenerate() } : nil) }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var editor: some View {
        VStack(alignment: .leading, spacing: 8) {
            TextField("Message", text: $text, axis: .vertical).textFieldStyle(.plain).lineLimit(1...12)
                .padding(8).overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(DarkPalette.border))
                .onSubmit(resend)
            HStack(spacing: 8) {
                Text("Answers after this message will be replaced.").font(.caption).foregroundStyle(DarkPalette.muted)
                Button("Cancel") { editing = false }.keyboardShortcut(.cancelAction)
                Button("Resend") { resend() }.disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.isStreaming)
            }
        }
    }

    private func resend() {
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, !model.isStreaming else { return }
        editing = false
        model.editAndResend(message.id, text: t)
    }
}

/// Tool activity as a compact bordered list of steps with status dots. Click a step for its details and actions.
struct DarkSteps: View {
    let activities: [MessageActivity]
    @State private var open: Set<String> = []

    var body: some View {
        VStack(spacing: 0) {
            ForEach(Array(activities.enumerated()), id: \.element.id) { i, a in
                VStack(alignment: .leading, spacing: 6) {
                    Button { withAnimation(Theme.snappy) { if open.contains(a.id) { open.remove(a.id) } else { open.insert(a.id) } } } label: {
                        DarkStepLine(activity: a).contentShape(Rectangle())
                    }.buttonStyle(.plain)
                    if open.contains(a.id) { ActivityChip(activity: a).padding(.bottom, 4).transition(.opacity) }
                }
                .padding(.horizontal, 10).padding(.vertical, 6)
                .overlay(alignment: .top) { if i > 0 { Rectangle().fill(DarkPalette.hairline).frame(height: 1) } }
            }
        }
        .font(.system(size: 12))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(DarkPalette.sidebarBorder))
        .padding(.vertical, 4)
        .animation(Theme.gentle, value: activities.count)
    }
}

/// One step: dot, title, detail, and a short status on the right.
struct DarkStepLine: View {
    let activity: MessageActivity
    var body: some View {
        HStack(spacing: 8) {
            DarkDot(color: DarkPalette.dot(forActivity: activity.status))
            Text(activity.title).foregroundStyle(DarkPalette.pillText).lineLimit(1)
            if let d = activity.detail, !d.isEmpty, !["memory_used", "files", "vault_used", "memory_saved"].contains(activity.kind) {
                Text(d).font(.system(size: 12, design: .monospaced)).foregroundStyle(DarkPalette.codeText).lineLimit(1).truncationMode(.tail)
            }
            Spacer(minLength: 6)
            switch activity.status {
            case "waiting_approval": Text("waiting for you").foregroundStyle(DarkPalette.waitingText)
            case "running": Text("running").foregroundStyle(DarkPalette.muted)
            case "error": Text("failed").foregroundStyle(Color.red.opacity(0.8))
            default: if let code = activity.exitCode, code != 0 { Text("exit \(code)").foregroundStyle(DarkPalette.waitingText) }
            }
        }
    }
}

/// The Dark design's browser toggle (⇧⌘B): the same action as Classic's floating globe button, drawn as a flat pill.
struct DarkBrowserButton: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let open = model.browser.isOpen
        Button { model.browser.toggle() } label: {
            HStack(spacing: 5) {
                Image(systemName: open ? "sidebar.right" : "globe").font(.system(size: 11))
                Text("Browser")
            }
            .font(.system(size: 12)).foregroundStyle(open ? DarkPalette.text : DarkPalette.pillText)
            .padding(.horizontal, 10).padding(.vertical, 3)
            .background(Capsule().fill(open ? DarkPalette.itemOn : .clear))
            .overlay(Capsule().strokeBorder(DarkPalette.border))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain).help(open ? "Hide the browser (⇧⌘B)" : "Open the browser (⇧⌘B)")
    }
}
