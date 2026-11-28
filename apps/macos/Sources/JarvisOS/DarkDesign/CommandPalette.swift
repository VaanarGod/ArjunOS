import SwiftUI
import JarvisCore

/// ⌘K: type to find a section or a chat, then Return to jump there. Arrow keys move, Escape closes.
struct CommandPalette: View {
    @Environment(AppModel.self) private var model
    @Environment(DarkUIState.self) private var ui
    @State private var query = ""
    @State private var index = 0
    @FocusState private var focused: Bool

    struct Item: Identifiable {
        let id: String
        let symbol: String
        let title: String
        let kind: String
        let run: @MainActor () -> Void
    }

    private var items: [Item] {
        var out: [Item] = []
        out.append(Item(id: "new", symbol: "square.and.pencil", title: "New chat", kind: "Action") { model.newConversation() })
        out.append(Item(id: "browser", symbol: "globe", title: model.browser.isOpen ? "Hide browser" : "Show browser", kind: "Action") { model.browser.toggle() })
        for s in NavSection.allCases where s != .chat {
            out.append(Item(id: "nav-\(s.rawValue)", symbol: s.symbol, title: s.rawValue, kind: "Section") { model.selection = s })
        }
        out.append(Item(id: "settings", symbol: "gearshape", title: "Settings", kind: "Window") { model.openSettings() })
        for p in SettingsSection.groups.flatMap(\.items) {
            out.append(Item(id: "settings-\(p.rawValue)", symbol: p.symbol, title: "Settings: " + p.title, kind: "Settings") { model.openSettings(p) })
        }
        for c in model.conversations {
            out.append(Item(id: "chat-\(c.id)", symbol: "bubble.left", title: c.title, kind: "Chat") { model.select(c) })
        }
        let q = query.trimmingCharacters(in: .whitespaces).lowercased()
        guard !q.isEmpty else { return Array(out.prefix(14)) }
        let hits = out.filter { $0.title.lowercased().contains(q) }
        return Array(hits.sorted { ($0.title.lowercased().hasPrefix(q) ? 0 : 1) < ($1.title.lowercased().hasPrefix(q) ? 0 : 1) }.prefix(30))
    }

    var body: some View {
        let list = items
        ZStack(alignment: .top) {
            Color.black.opacity(0.35).ignoresSafeArea().onTapGesture { close() }
            VStack(spacing: 0) {
                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass").foregroundStyle(DarkPalette.muted)
                    TextField("Go to a section or chat…", text: $query).textFieldStyle(.plain).font(.system(size: 14)).focused($focused)
                        .onSubmit { pick(list) }
                    Text("esc").font(.system(size: 11, design: .monospaced)).foregroundStyle(DarkPalette.kbdText)
                        .padding(.horizontal, 5).background(DarkPalette.kbd, in: RoundedRectangle(cornerRadius: 4))
                }
                .padding(.horizontal, 14).padding(.vertical, 11)
                Rectangle().fill(DarkPalette.hairline).frame(height: 1)
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(spacing: 1) {
                            ForEach(Array(list.enumerated()), id: \.element.id) { i, item in
                                Button { index = i; pick(list) } label: {
                                    HStack(spacing: 10) {
                                        Image(systemName: item.symbol).frame(width: 16).foregroundStyle(DarkPalette.muted)
                                        Text(item.title).lineLimit(1)
                                        Spacer()
                                        Text(item.kind).font(.system(size: 11)).foregroundStyle(DarkPalette.muted)
                                    }
                                    .padding(.horizontal, 10).padding(.vertical, 7)
                                    .background(RoundedRectangle(cornerRadius: 7).fill(i == index ? DarkPalette.itemOn : .clear))
                                    .contentShape(Rectangle())
                                }
                                .buttonStyle(.plain).id(i)
                            }
                            if list.isEmpty { Text("Nothing matches.").foregroundStyle(DarkPalette.muted).padding(14) }
                        }
                        .padding(6)
                    }
                    .frame(maxHeight: 340)
                    .onChange(of: index) { _, i in proxy.scrollTo(i) }
                }
            }
            .font(.system(size: 13))
            .foregroundStyle(DarkPalette.text)
            .frame(width: 520)
            .background(DarkPalette.sidebar, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(DarkPalette.border))
            .shadow(color: .black.opacity(0.45), radius: 24, y: 10)
            .padding(.top, 90)
        }
        .onAppear { focused = true }
        .onChange(of: query) { _, _ in index = 0 }
        .onKeyPress(.downArrow) { index = min(index + 1, max(list.count - 1, 0)); return .handled }
        .onKeyPress(.upArrow) { index = max(index - 1, 0); return .handled }
        .onKeyPress(.escape) { close(); return .handled }
        .onExitCommand { close() }
    }

    private func pick(_ list: [Item]) {
        guard list.indices.contains(index) else { return }
        let item = list[index]
        close()
        item.run()
    }
    private func close() { ui.paletteOpen = false }
}
