import SwiftUI
import AppKit
import JarvisCore

/// Sidebar groups of the Dark design. Derived from `NavSection` so every section is reachable:
/// anything not placed in Work or Know (or pinned) lands in More.
enum DarkNav {
    static let work: [NavSection] = [.crew, .agents]                // the Browser row and the Workspace tools follow these
    static let know: [NavSection] = [.memory, .knowledge]
    static let pinned: [NavSection] = [.chat]                       // the Chats group
    static var more: [NavSection] {
        NavSection.allCases.filter { !pinned.contains($0) && !work.contains($0) && !know.contains($0) && !NavSection.workTools.contains($0) }
    }

    static func title(_ s: NavSection) -> String { s == .chat ? "New chat" : s.rawValue }
}

struct DarkSidebar: View {
    @Environment(AppModel.self) private var model
    @Environment(DarkUIState.self) private var ui
    @State private var showAllChats = false
    @State private var searching = false
    @FocusState private var searchFocused: Bool
    @AppStorage("darkSidebarMoreOpen") private var moreOpen = true
    @AppStorage("darkSidebarWorkOpen") private var workOpen = true
    private let chatLimit = 8

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            goField.padding(.top, 40).padding(.bottom, 8)
            ScrollView {
                VStack(alignment: .leading, spacing: 2) {
                    chats
                    collapsible("Work", open: $workOpen, dot: !workOpen && NavSection.workTools.contains(model.selection) ? DarkPalette.accentSoft : nil)
                    if workOpen {
                        ForEach(DarkNav.work) { navRow($0) }
                        DarkSideRow(symbol: "globe", title: "Browser", selected: false, trailing: model.browser.isOpen ? "open" : nil) { model.browser.toggle() }
                        ForEach(NavSection.workTools) { navRow($0) }
                    }
                    group("Know")
                    ForEach(DarkNav.know) { navRow($0) }
                    collapsible("More", open: $moreOpen, dot: !moreOpen && !model.approvals.isEmpty ? DarkPalette.waiting : nil)
                    if moreOpen { ForEach(DarkNav.more) { navRow($0) } }
                }
            }
            .scrollIndicators(.hidden)
            Rectangle().fill(DarkPalette.hairline).frame(height: 1).padding(.vertical, 4)
            DarkSideRow(symbol: "gearshape", title: "Settings", selected: false, trailing: "⌘,") { model.openSettings() }
            footer
        }
        .padding(.horizontal, 12).padding(.bottom, 10)
        .font(.system(size: 13))
    }

    /// Profile (opens Settings → Profile) and the bridge state, like the Classic sidebar's footer.
    private var footer: some View {
        Button { model.openSettings(.profile) } label: {
            HStack(spacing: 8) {
                ZStack {
                    Circle().fill(DarkPalette.accent.opacity(0.28))
                    Text(String(model.userLabel.prefix(1)).uppercased()).font(.system(size: 11, weight: .semibold))
                }
                .frame(width: 24, height: 24)
                VStack(alignment: .leading, spacing: 0) {
                    Text(model.userLabel).lineLimit(1)
                    BridgeBadge().scaleEffect(0.92, anchor: .leading)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 8).padding(.vertical, 5)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).help("Your profile")
        .padding(.top, 4)
    }

    private func collapsible(_ title: String, open: Binding<Bool>, dot: Color?) -> some View {
        Button { withAnimation(Theme.snappy) { open.wrappedValue.toggle() } } label: {
            HStack {
                Text(title)
                Spacer()
                if let dot { DarkDot(color: dot) }
                Image(systemName: open.wrappedValue ? "chevron.up" : "chevron.down").font(.system(size: 9, weight: .semibold))
            }
            .font(.system(size: 11.5)).foregroundStyle(DarkPalette.muted)
            .padding(.horizontal, 8).padding(.top, 10).padding(.bottom, 3)
            .contentShape(Rectangle())
        }.buttonStyle(.plain)
    }

    private var goField: some View {
        Button { ui.paletteOpen = true } label: {
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass").font(.system(size: 11))
                Text("Go to or ask…")
                Spacer()
                Text("⌘K").font(.system(size: 11, design: .monospaced)).foregroundStyle(DarkPalette.kbdText)
                    .padding(.horizontal, 5).background(DarkPalette.kbd, in: RoundedRectangle(cornerRadius: 4))
            }
            .foregroundStyle(DarkPalette.fieldText)
            .padding(.horizontal, 10).padding(.vertical, 6)
            .background(DarkPalette.field, in: RoundedRectangle(cornerRadius: 8))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).help("Go to a section or chat (⌘K)")
    }

    private func group(_ title: String) -> some View {
        Text(title).font(.system(size: 11.5)).foregroundStyle(DarkPalette.muted)
            .padding(.horizontal, 8).padding(.top, 10).padding(.bottom, 3)
    }

    private func navRow(_ s: NavSection) -> some View {
        DarkSideRow(symbol: s.symbol, title: DarkNav.title(s), selected: model.selection == s, trailing: Sidebar.badge(s, model)) { model.selection = s }
    }

    // MARK: Chats

    private var sortedChats: [Conversation] {
        ChatRunStatus.sorted(model.filteredConversations, streamingID: model.streamingConversationID, approvalsPending: !model.approvals.isEmpty)
    }

    @ViewBuilder private var chats: some View {
        HStack {
            Text("Chats")
            Spacer()
            Button { searching.toggle(); if searching { searchFocused = true } else { model.searchText = "" } } label: {
                Image(systemName: "magnifyingglass").font(.system(size: 10.5, weight: .semibold)).frame(width: 18, height: 18).contentShape(Rectangle())
            }
            .buttonStyle(.plain).help("Search chats (titles and text)")
            Button { model.newConversation() } label: { Image(systemName: "plus").font(.system(size: 11, weight: .semibold)).frame(width: 18, height: 18).contentShape(Rectangle()) }
                .buttonStyle(.plain).help("New chat (⌘N)")
        }
        .font(.system(size: 11.5)).foregroundStyle(DarkPalette.muted)
        .padding(.horizontal, 8).padding(.top, 4).padding(.bottom, 3)

        if searching || !model.searchText.isEmpty {
            HStack(spacing: 6) {
                TextField("Search chats", text: Bindable(model).searchText).textFieldStyle(.plain).focused($searchFocused)
                    .onExitCommand { model.searchText = ""; searching = false }
                if !model.searchText.isEmpty {
                    Button { model.searchText = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(DarkPalette.muted) }.buttonStyle(.plain)
                }
            }
            .font(.system(size: 12)).padding(.horizontal, 8).padding(.vertical, 5)
            .background(DarkPalette.field, in: RoundedRectangle(cornerRadius: 7))
            .padding(.bottom, 4)
        }
        let all = sortedChats
        let shown = showAllChats ? all : Array(all.prefix(chatLimit))
        ForEach(shown) { c in DarkChatRow(conversation: c) }
        if all.count > chatLimit {
            Button(showAllChats ? "Show fewer" : "Show all (\(all.count))") { withAnimation(Theme.snappy) { showAllChats.toggle() } }
                .buttonStyle(.plain).font(.system(size: 11.5)).foregroundStyle(DarkPalette.muted).padding(.horizontal, 8).padding(.vertical, 4)
        }
        if !model.conversations.isEmpty && all.isEmpty {
            Text("No matches.").font(.caption).foregroundStyle(DarkPalette.muted).padding(.horizontal, 8).padding(.vertical, 4)
        }
        if model.conversations.isEmpty {
            Text("Your conversations will appear here.").font(.caption).foregroundStyle(DarkPalette.muted).padding(.horizontal, 8).padding(.vertical, 4)
        }
    }
}

struct DarkSideRow: View {
    let symbol: String, title: String
    var selected: Bool
    var trailing: String? = nil
    let action: () -> Void
    @State private var hovering = false
    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: symbol).font(.system(size: 12)).frame(width: 16).foregroundStyle(selected ? Color.white : DarkPalette.muted)
                Text(title).lineLimit(1)
                Spacer(minLength: 4)
                if let trailing { Text(trailing).font(.system(size: 11)).foregroundStyle(DarkPalette.fieldText) }
            }
            .foregroundStyle(selected ? Color.white : DarkPalette.item)
            .padding(.horizontal, 8).padding(.vertical, 6)
            .background(RoundedRectangle(cornerRadius: 7).fill(selected ? DarkPalette.itemOn : (hovering ? DarkPalette.itemOn.opacity(0.5) : .clear)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct DarkChatRow: View {
    @Environment(AppModel.self) private var model
    let conversation: Conversation
    @State private var hovering = false

    private var status: ChatRunStatus {
        ChatRunStatus.of(conversation.id, streamingID: model.streamingConversationID, approvalsPending: !model.approvals.isEmpty)
    }
    private var selected: Bool { model.currentID == conversation.id && model.selection == .chat }

    var body: some View {
        Button { model.select(conversation) } label: {
            HStack(spacing: 8) {
                DarkDot(color: color)
                Text(conversation.title).lineLimit(1)
                Spacer(minLength: 4)
                if status == .waiting { Text("needs you").font(.system(size: 11)).foregroundStyle(DarkPalette.fieldText) }
            }
            .foregroundStyle(selected ? Color.white : DarkPalette.item)
            .padding(.horizontal, 8).padding(.vertical, 6)
            .background(RoundedRectangle(cornerRadius: 7).fill(selected ? DarkPalette.itemOn : (hovering ? DarkPalette.itemOn.opacity(0.5) : .clear)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .help(status == .waiting ? "Waiting for your approval" : (status == .streaming ? "Writing an answer" : conversation.title))
        .contextMenu {
            Button("Export as Markdown…") { export() }
            Button("Delete", role: .destructive) { model.deleteConversation(conversation) }
        }
    }

    private var color: Color {
        switch status { case .streaming: DarkPalette.accentSoft; case .waiting: DarkPalette.waiting; case .idle: DarkPalette.idle }
    }

    private func export() {
        let p = NSSavePanel(); p.nameFieldStringValue = "\(conversation.title).md"
        if p.runModal() == .OK, let u = p.url { try? ConversationStore.exportMarkdown(model.fullConversation(conversation)).write(to: u, atomically: true, encoding: .utf8) }
    }
}
