import SwiftUI
import AppKit
import JarvisCore

struct Sidebar: View {
    @Environment(AppModel.self) private var model
    @AppStorage("sidebarMoreOpen") private var showMore = false
    @AppStorage("sidebarWorkOpen") private var showWork = false
    @Namespace private var pill

    /// Sections behind "More" (everything that is not pinned at the top or a Workspace tool).
    static let pinned: [NavSection] = [.chat, .crew, .agents, .memory, .knowledge]
    static var more: [NavSection] { NavSection.allCases.filter { !pinned.contains($0) && !NavSection.workTools.contains($0) } }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            searchPill.padding(.top, 34).padding(.bottom, 6)
            NavRow(ns: pill, symbol: NavSection.chat.symbol, title: "New chat", selected: model.selection == .chat && model.currentIsEmpty) { model.newConversation() }
            NavRow(ns: pill, symbol: "globe", title: "Browser", selected: false, badge: model.browser.isOpen ? "open" : nil) { model.browser.toggle() }
            row(.crew)
            row(.agents)
            // A plain button instead of DisclosureGroup: on macOS the group draws its own triangle,
            // which doubled up with our chevron.
            SidebarFold(title: "Work", open: $showWork,
                        dot: !showWork && NavSection.workTools.contains(model.selection) ? Theme.accent : nil)
            if showWork { ForEach(NavSection.workTools) { row($0) } }
            row(.memory)
            row(.knowledge)
            SidebarFold(title: "More", open: $showMore, dot: !showMore && !model.approvals.isEmpty ? .orange : nil)
            if showMore { ForEach(Self.more) { row($0) } }

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    ForEach(groups, id: \.day) { g in
                        Text(title(for: g.day)).font(.caption).foregroundStyle(.secondary).padding(.horizontal, 12).padding(.top, 14).padding(.bottom, 4)
                        ForEach(g.items) { c in HistoryRow(conversation: c).transition(.opacity.combined(with: .move(edge: .leading))) }
                    }
                    if model.conversations.isEmpty {
                        Text("Your conversations will appear here.").font(.caption).foregroundStyle(.tertiary).padding(12)
                    } else if model.filteredConversations.isEmpty {
                        Text("No matches.").font(.caption).foregroundStyle(.tertiary).padding(12)
                    }
                }
                .animation(Theme.smooth, value: model.conversations.count)
            }.scrollIndicators(.hidden)

            footer
        }
        .padding(.horizontal, 10).padding(.bottom, 10)
        .animation(Theme.snappy, value: model.selection)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 28, style: .continuous))
    }

    private func row(_ s: NavSection) -> some View {
        NavRow(ns: pill, symbol: s.symbol, title: s.rawValue, selected: model.selection == s, badge: Self.badge(s, model)) { model.selection = s }
    }

    /// The small label on the right of a row (shared with the Dark sidebar).
    @MainActor static func badge(_ s: NavSection, _ model: AppModel) -> String? {
        switch s {
        case .tasks: model.approvals.isEmpty ? nil : "\(model.approvals.count)"
        case .knowledge: model.vault.active ? "Obsidian" : nil
        default: nil
        }
    }

    private var searchPill: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField("Search chats", text: Bindable(model).searchText).textFieldStyle(.plain)
            if !model.searchText.isEmpty {
                Button { model.searchText = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }.buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 8)
        .background(Color.white.opacity(0.06), in: Capsule())
        .overlay(Capsule().strokeBorder(Theme.hairline))
    }

    private var footer: some View {
        HStack(spacing: 10) {
            Button { model.openSettings(.profile) } label: {
                HStack(spacing: 10) {
                    ZStack { Circle().fill(Theme.accent.opacity(0.25)); Text(String(model.userLabel.prefix(1)).uppercased()).font(.callout.bold()) }
                        .frame(width: 30, height: 30)
                    VStack(alignment: .leading, spacing: 0) {
                        Text(model.userLabel).font(.callout).lineLimit(1)
                        BridgeBadge()
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain).help("Your profile")
            Spacer()
            Button { model.openSettings() } label: { Image(systemName: "gearshape").foregroundStyle(Color.secondary) }
                .buttonStyle(.plain).help("Settings (⌘,)")
        }.padding(.horizontal, 8).padding(.top, 8)
    }

    private struct Group_: Identifiable { var day: Date; var items: [Conversation]; var id: Date { day } }
    private var groups: [Group_] {
        let cal = Calendar.current
        let dict = Dictionary(grouping: model.filteredConversations) { cal.startOfDay(for: $0.updatedAt) }
        return dict.keys.sorted(by: >).map { Group_(day: $0, items: dict[$0]!.sorted { $0.updatedAt > $1.updatedAt }) }
    }
    private func title(for day: Date) -> String {
        let cal = Calendar.current
        if cal.isDateInToday(day) { return "Today" }
        if cal.isDateInYesterday(day) { return "Yesterday" }
        return day.formatted(.dateTime.month(.abbreviated).day())
    }
}

struct NavRow: View {
    let ns: Namespace.ID
    let symbol: String, title: String
    var selected: Bool
    var badge: String? = nil
    let action: () -> Void
    @State private var pressed = false
    var body: some View {
        Button(action: action) {
            HStack(spacing: 12) {
                Image(systemName: symbol).frame(width: 20)
                Text(title).lineLimit(1)
                Spacer()
                if let badge {
                    Text(badge).font(.caption2).padding(.horizontal, 6).padding(.vertical, 2)
                        .background(Color.white.opacity(0.10), in: Capsule()).foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .background {
                if selected {
                    RoundedRectangle(cornerRadius: 12, style: .continuous).fill(Color.white.opacity(0.12))
                        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Color.white.opacity(0.12)))
                        .matchedGeometryEffect(id: "navpill", in: ns)      // the highlight slides between rows
                }
            }
            .hoverFill(cornerRadius: 12, strength: selected ? 0 : 0.06)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

struct HistoryRow: View {
    @Environment(AppModel.self) private var model
    let conversation: Conversation
    var body: some View {
        Button { model.select(conversation) } label: {
            HStack(spacing: 10) {
                Image(systemName: "circle").font(.system(size: 6)).foregroundStyle(.secondary)
                Text(conversation.title).lineLimit(1)
                Spacer()
            }
            .padding(.horizontal, 12).padding(.vertical, 7)
            .background(model.currentID == conversation.id && model.selection == .chat ? Color.white.opacity(0.08) : Color.clear,
                        in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .hoverFill(cornerRadius: 10, strength: 0.05)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .contextMenu {
            Button("Export as Markdown…") { export() }
            Button("Delete", role: .destructive) { model.deleteConversation(conversation) }
        }
    }
    private func export() {
        let p = NSSavePanel(); p.nameFieldStringValue = "\(conversation.title).md"
        if p.runModal() == .OK, let u = p.url { try? ConversationStore.exportMarkdown(model.fullConversation(conversation)).write(to: u, atomically: true, encoding: .utf8) }
    }
}

/// A collapsible sidebar heading with exactly one chevron (shown on the right).
private struct SidebarFold: View {
    let title: String
    @Binding var open: Bool
    var dot: Color? = nil

    var body: some View {
        Button { withAnimation(Theme.snappy) { open.toggle() } } label: {
            HStack(spacing: 8) {
                // The chevron leads, so a narrow sidebar (icon rail) shows exactly one arrow in the icon column.
                Image(systemName: "chevron.down").font(.caption2.weight(.semibold))
                    .rotationEffect(.degrees(open ? 0 : -90)).frame(width: 16)
                Text(title).font(.callout).lineLimit(1)
                Spacer(minLength: 0)
                if let dot { Circle().fill(dot).frame(width: 7, height: 7) }
            }
            .foregroundStyle(.secondary)
            .padding(.horizontal, 12).padding(.vertical, 6)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("\(title), \(open ? "expanded" : "collapsed")")
    }
}
