import SwiftUI
import AppKit
import JarvisCore

// SPDX-License-Identifier: AGPL-3.0-only
// Knowledge -> Graph: your knowledge base as a 3D map you can turn, zoom, search, filter and read. Notes are nodes, [[links]] are lines.
// The map itself is drawn by the bundled web page (GraphWebView); everything around it is native.

@MainActor
struct GraphScreen: View {
    @Environment(AppModel.self) private var app
    @State private var gm = GraphModel.shared
    @State private var showFilters = false
    @FocusState private var searchFocused: Bool
    @AppStorage("kgHintSeen") private var hintSeen = false

    private let panelWidth: CGFloat = 380
    private let corner: CGFloat = 20

    var body: some View {
        ZStack(alignment: .topLeading) {
            RoundedRectangle(cornerRadius: corner, style: .continuous)
                .fill(RadialGradient(colors: [Color(red: 0.07, green: 0.08, blue: 0.12), Color.black.opacity(0.55)], center: .center, startRadius: 40, endRadius: 700))
            content
            if gm.hasMap, gm.webError == nil { overlays }
            if gm.selectedID != nil, gm.webError == nil || gm.note != nil { reader.transition(.move(edge: .trailing).combined(with: .opacity)) }
            // ⌘F focuses the search box
            Button("") { searchFocused = true }.keyboardShortcut("f", modifiers: .command).opacity(0).frame(width: 0, height: 0).accessibilityHidden(true)
        }
        .clipShape(RoundedRectangle(cornerRadius: corner, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: corner, style: .continuous).strokeBorder(Theme.hairline))
        .padding(.horizontal, 16).padding(.bottom, 16).padding(.top, 2)
        .animation(Theme.smooth, value: gm.selectedID)
        .task { await gm.run(app: app) }
        .onAppear { gm.setActive(!app.windowIdle) }
        .onDisappear { gm.setActive(false) }
        .onChange(of: app.windowIdle) { _, idle in gm.setActive(!idle) }
        .onChange(of: gm.searchFocusToken) { _, _ in searchFocused = true }
    }

    // MARK: Canvas and states

    @ViewBuilder private var content: some View {
        if let err = gm.loadError, gm.meta == nil {
            state("exclamationmark.triangle", "Can't read your knowledge base", err, action: ("Try again", { Task { await gm.refresh(force: true) } }))
        } else if gm.meta == nil {
            VStack(spacing: 10) { ProgressView().controlSize(.small); Text("Reading your knowledge base…").font(.callout).foregroundStyle(.secondary) }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if gm.meta?.exists == false {
            state("circle.hexagongrid", "No knowledge base yet",
                  "Turn on Personal knowledge and run your first analysis (Knowledge, then Personal). The notes it writes appear here as a map you can explore.", action: nil)
        } else if gm.nodeCount == 0 {
            state("circle.hexagongrid", "Nothing to map yet",
                  gm.meta?.indexing == true ? "Your notes are still being indexed. The map appears as soon as they are." : "The knowledge base folder has no notes in it yet.",
                  action: ("Check again", { Task { await gm.refresh(force: true) } }))
        } else if let err = gm.webError {
            state("cube.transparent", "The 3D view isn't available", "\(err)\n\nSearch and the note reader still work.", action: nil)
        } else {
            GraphWebView(model: gm)
        }
    }

    private func state(_ icon: String, _ title: String, _ detail: String, action: (String, () -> Void)?) -> some View {
        VStack(spacing: 12) {
            Image(systemName: icon).font(.system(size: 34, weight: .light)).foregroundStyle(.secondary)
            Text(title).font(.title3.weight(.semibold))
            Text(detail).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 420)
            if let action { Button(action.0, action: action.1).buttonStyle(.glassButton) }
        }
        .padding(32).frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    // MARK: Overlays

    private var panelOpen: Bool { gm.selectedID != nil }

    private var overlays: some View {
        ZStack(alignment: .topLeading) {
            VStack(alignment: .leading, spacing: 8) {
                searchBar
                if gm.resultsOpen { resultsList }
                chips
            }
            .padding(14).frame(maxWidth: .infinity, alignment: .topLeading)
            .padding(.trailing, panelOpen ? panelWidth + 28 : 0)
            toolbar
            VStack { Spacer(); HStack(alignment: .bottom) { stats; Spacer() } }.padding(14)
            if !hintSeen && !panelOpen { hint }
        }
    }

    private var searchBar: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField("Search your knowledge", text: Binding(get: { gm.query }, set: { gm.query = $0; gm.queryChanged() }))
                .textFieldStyle(.plain).focused($searchFocused)
                .onExitCommand { if gm.query.isEmpty { searchFocused = false } else { gm.clearSearch() } }
            if gm.searching { ProgressView().controlSize(.mini) }
            if !gm.query.isEmpty {
                Button { gm.clearSearch() } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                    .buttonStyle(.plain).help("Clear search").accessibilityLabel("Clear search")
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 8).frame(width: 340)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private var resultsList: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let e = gm.searchError { Text(e).font(.caption).foregroundStyle(.orange).padding(10) }
            else if gm.hits.isEmpty && !gm.searching { Text("No notes match. Try fewer or different words.").font(.callout).foregroundStyle(.secondary).padding(12) }
            else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(gm.hits.prefix(40)) { hit in
                            Button { gm.resultsOpen = false; gm.select(hit.path, fly: true) } label: {
                                HStack(alignment: .top, spacing: 8) {
                                    Circle().fill(gm.categoryColor(categoryName(of: hit.path))).frame(width: 8, height: 8).padding(.top, 5)
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(hit.title).font(.callout.weight(.medium)).lineLimit(1)
                                        if !hit.excerpt.isEmpty { Text(hit.excerpt).font(.caption).foregroundStyle(.secondary).lineLimit(2) }
                                    }
                                    Spacer(minLength: 0)
                                }
                                .padding(.horizontal, 10).padding(.vertical, 6).contentShape(Rectangle())
                            }
                            .buttonStyle(.plain).hoverFill()
                        }
                    }.padding(4)
                }
                .frame(maxHeight: 280)
            }
        }
        .frame(width: 340)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    /// A note's category is its top folder; a note at the root is the generated contents page or a loose note (same rule as the bridge).
    private func categoryName(of path: String) -> String {
        if let slash = path.firstIndex(of: "/") { return String(path[path.startIndex..<slash]) }
        return path.lowercased().hasPrefix("readme") ? "Overview" : "Loose notes"
    }

    private var chips: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(gm.categories) { c in
                    let hidden = gm.hiddenCategories.contains(c.name)
                    Button {
                        if NSEvent.modifierFlags.contains(.option) { gm.isolateCategory(c.name) } else { gm.toggleCategory(c.name) }
                    } label: {
                        HStack(spacing: 6) {
                            Circle().fill(hidden ? Color.clear : Color(kgHex: c.color)).overlay(Circle().strokeBorder(Color(kgHex: c.color), lineWidth: 1.5)).frame(width: 9, height: 9)
                            Text(c.name).font(.caption.weight(.medium))
                            Text("\(c.count)").font(.caption2).foregroundStyle(.secondary)
                        }
                        .padding(.horizontal, 10).padding(.vertical, 5).opacity(hidden ? 0.5 : 1)
                        .liquidGlass(in: Capsule(), interactive: true)
                    }
                    .buttonStyle(.plain)
                    .help(hidden ? "Show \(c.name). Option-click shows only \(c.name)." : "Hide \(c.name). Option-click shows only \(c.name).")
                    .accessibilityLabel("\(c.name), \(c.count) notes, \(hidden ? "hidden" : "shown")")
                }
            }
            .padding(.vertical, 2)
        }
        .frame(maxWidth: 560)
    }

    private var toolbar: some View {
        HStack {
            Spacer()
            GlassGroup(spacing: 8) {
                HStack(spacing: 8) {
                    toolButton("line.3.horizontal.decrease", "Filters", active: gm.activeFilterCount > 0, badge: gm.activeFilterCount) { showFilters.toggle() }
                        .popover(isPresented: $showFilters, arrowEdge: .bottom) { filterPanel }
                    toolButton("textformat", gm.labels ? "Hide labels" : "Show labels", active: gm.labels) { gm.setLabels(!gm.labels) }
                    toolButton("rotate.3d", gm.autoRotate ? "Stop rotating" : "Rotate slowly", active: gm.autoRotate) { gm.setAutoRotate(!gm.autoRotate) }
                    toolButton("pin", gm.frozen ? "Let notes move again" : "Freeze the layout", active: gm.frozen) { gm.setFrozen(!gm.frozen) }
                    toolButton("viewfinder", "Fit everything in view", active: false) { gm.resetView() }
                    toolButton("minus", "Zoom out", active: false) { gm.zoom(1.3) }
                    toolButton("plus", "Zoom in", active: false) { gm.zoom(0.77) }
                }
            }
        }
        .padding(14).padding(.trailing, panelOpen ? panelWidth + 28 : 0)
        .frame(maxWidth: .infinity, alignment: .topTrailing).allowsHitTesting(true)
    }

    private func toolButton(_ symbol: String, _ help: String, active: Bool, badge: Int = 0, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 13, weight: .medium)).foregroundStyle(active ? Color.white : Color.primary)
                .overlay(alignment: .topTrailing) {
                    if badge > 0 { Text("\(badge)").font(.system(size: 9, weight: .bold)).foregroundStyle(.white).padding(.horizontal, 4).background(Theme.accent, in: Capsule()).offset(x: 10, y: -9) }
                }
        }
        .buttonStyle(GlassCircleButtonStyle(tint: active ? Theme.accent.opacity(0.55) : nil, size: 32))
        .help(help).accessibilityLabel(help)
    }

    private var stats: some View {
        HStack(spacing: 8) {
            if let s = gm.meta?.stats {
                Text("\(s.notes) notes · \(s.links) links").font(.caption.weight(.medium))
                if gm.meta?.truncated == true, let total = gm.meta?.total { Text("showing the \(s.notes) most connected of \(total)").font(.caption).foregroundStyle(.orange) }
            }
            if gm.meta?.indexing == true { ProgressView().controlSize(.mini); Text("indexing").font(.caption).foregroundStyle(.secondary) }
            if gm.stale { Image(systemName: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(.orange).help("The latest update couldn't be loaded. This is the last good map.") }
            else if let t = gm.updatedAt { (Text("updated ") + Text(t, style: .relative)).font(.caption).foregroundStyle(.secondary) }
        }
        .padding(.horizontal, 12).padding(.vertical, 6).liquidGlass(in: Capsule())
    }

    private var hint: some View {
        VStack { Spacer()
            Text("Drag to rotate  ·  Scroll or pinch to zoom  ·  Shift-drag to move  ·  Click a note to read it  ·  Double-click to fly to it")
                .font(.caption).foregroundStyle(.secondary).padding(.horizontal, 14).padding(.vertical, 7).liquidGlass(in: Capsule())
                .onTapGesture { hintSeen = true }
                .task { try? await Task.sleep(for: .seconds(14)); hintSeen = true }
                .padding(.bottom, 52)
        }
        .frame(maxWidth: .infinity).transition(.opacity)
    }

    // MARK: Filters

    private var filterPanel: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Filters").font(.headline)
            VStack(alignment: .leading, spacing: 6) {
                Text("SHOW").font(.caption2.weight(.semibold)).foregroundStyle(.secondary)
                Picker("", selection: Binding(get: { gm.origin }, set: { gm.setOrigin($0) })) {
                    ForEach(GraphModel.Origin.allCases) { Text($0.label).tag($0) }
                }.labelsHidden().pickerStyle(.menu)
                Toggle("Notes with no links", isOn: Binding(get: { gm.showOrphans }, set: { gm.setShowOrphans($0) }))
                Toggle("Contents page links", isOn: Binding(get: { gm.showIndexLinks }, set: { gm.setShowIndexLinks($0) }))
                    .help("The generated README links to every note. Showing those links pulls the whole map toward it.")
            }
            VStack(alignment: .leading, spacing: 6) {
                Text("FOCUS ON THE SELECTED NOTE").font(.caption2.weight(.semibold)).foregroundStyle(.secondary)
                Picker("", selection: Binding(get: { gm.focusDepth }, set: { gm.setFocusDepth($0) })) {
                    Text("Off").tag(0); Text("1 link").tag(1); Text("2").tag(2); Text("3").tag(3)
                }.labelsHidden().pickerStyle(.segmented).disabled(gm.selectedID == nil)
                Text(gm.selectedID == nil ? "Select a note to use this." : "Fades everything farther away than this many links.").font(.caption).foregroundStyle(.secondary)
            }
            if !gm.tags.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text("TAGS").font(.caption2.weight(.semibold)).foregroundStyle(.secondary)
                    ScrollView { LazyVGrid(columns: [GridItem(.adaptive(minimum: 80), spacing: 6)], alignment: .leading, spacing: 6) {
                        ForEach(gm.tags) { t in
                            let on = gm.activeTags.contains(t.tag)
                            Button { gm.toggleTag(t.tag) } label: {
                                Text("#\(t.tag) \(t.count)").font(.caption).lineLimit(1).padding(.horizontal, 8).padding(.vertical, 4)
                                    .background(on ? Theme.accent.opacity(0.5) : Color.white.opacity(0.08), in: Capsule())
                            }.buttonStyle(.plain)
                        }
                    } }.frame(maxHeight: 110)
                }
            }
            HStack {
                Button("Reset filters") { gm.resetFilters() }.buttonStyle(.glassButton).disabled(gm.activeFilterCount == 0)
                Spacer()
            }
        }
        .padding(16).frame(width: 300)
    }

    // MARK: Reader

    private var reader: some View {
        HStack { Spacer(minLength: 0)
            KGReaderPanel(gm: gm).frame(width: panelWidth)
                .padding(.vertical, 12).padding(.trailing, 12)
        }
    }
}

// MARK: - The note reader

private struct KGReaderPanel: View {
    let gm: GraphModel

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider().opacity(0.35)
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if gm.noteLoading { HStack { ProgressView().controlSize(.small); Text("Opening…").font(.callout).foregroundStyle(.secondary) } }
                    if let e = gm.noteError { ErrorStrip(text: e) }
                    if let n = gm.note {
                        KGNoteBody(blocks: gm.noteBlocks)
                        if n.truncated { Text("This note is long, so only the start is shown here.").font(.caption).foregroundStyle(.secondary) }
                        linkSection("LINKS TO", n.links.filter { $0.path != nil }.map { ($0.name, $0.path ?? "") })
                        linkSection("LINKED FROM", n.backlinks.map { ($0.title, $0.path) })
                        let dangling = n.links.filter { $0.path == nil }
                        if !dangling.isEmpty { Text("Mentions notes that don't exist yet: " + dangling.map { $0.name }.joined(separator: ", ")).font(.caption).foregroundStyle(.secondary) }
                    }
                }
                .padding(16).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
            }
        }
        .liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .environment(\.openURL, OpenURLAction { url in
            if let p = KGMarkdown.path(from: url) { gm.select(p, fly: true); return .handled }
            if ["http", "https", "mailto"].contains(url.scheme ?? "") { LinkRouter.open(url); return .handled }
            return .discarded
        })
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                if let n = gm.note {
                    Circle().fill(gm.categoryColor(n.category)).frame(width: 8, height: 8)
                    Text(n.category.uppercased()).font(.caption2.weight(.semibold)).foregroundStyle(.secondary)
                    Text(n.origin == "yours" ? "· written by you" : "· made by \(AppName.current)").font(.caption2).foregroundStyle(.secondary)
                }
                Spacer()
                Button { gm.select(nil, fly: false) } label: { Image(systemName: "xmark").font(.system(size: 11, weight: .semibold)) }
                    .buttonStyle(GlassCircleButtonStyle(size: 26)).help("Close").accessibilityLabel("Close note")
            }
            Text(gm.note?.title ?? gm.selectedID.map { ($0 as NSString).lastPathComponent.replacingOccurrences(of: ".md", with: "") } ?? "")
                .font(.title3.weight(.semibold)).lineLimit(3).textSelection(.enabled)
            if let n = gm.note {
                HStack(spacing: 12) {
                    (Text("Changed ") + Text(Date(timeIntervalSince1970: n.mtime), style: .date)).font(.caption).foregroundStyle(.secondary)
                    if !n.tags.isEmpty { Text(n.tags.map { "#\($0)" }.joined(separator: " ")).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                }
                HStack(spacing: 8) {
                    Button("Show on map") { gm.select(n.path, fly: true) }.buttonStyle(.glassButton)
                    Button("Reveal in Finder") { gm.reveal(n.path) }.buttonStyle(.glassButton).disabled(gm.fileURL(for: n.path) == nil)
                }
                .controlSize(.small)
            }
        }
        .padding(16)
    }

    @ViewBuilder private func linkSection(_ title: String, _ items: [(String, String)]) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.caption2.weight(.semibold)).foregroundStyle(.secondary)
                ForEach(Array(items.prefix(30).enumerated()), id: \.offset) { _, item in
                    Button { gm.select(item.1, fly: true) } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "arrow.up.right").font(.system(size: 9, weight: .semibold)).foregroundStyle(Theme.accent)
                            Text(item.0).font(.callout).lineLimit(1)
                            Spacer(minLength: 0)
                        }.contentShape(Rectangle())
                    }.buttonStyle(.plain)
                }
                if items.count > 30 { Text("and \(items.count - 30) more").font(.caption).foregroundStyle(.secondary) }
            }
        }
    }
}

struct KGNoteBody: View {                       // also used by Ask your Knowledge (Vault/AskKnowledgeView.swift)
    let blocks: [KGBlock]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, b in block(b) }
        }
    }

    @ViewBuilder private func block(_ b: KGBlock) -> some View {
        switch b {
        case .heading(let level, let t):
            inline(t).font(headingFont(level)).padding(.top, 4)
        case .paragraph(let t):
            inline(t).font(.callout)
        case .bullet(let depth, let t):
            HStack(alignment: .firstTextBaseline, spacing: 8) { Text("•").foregroundStyle(.secondary); inline(t) }.font(.callout).padding(.leading, CGFloat(depth) * 16)
        case .numbered(let n, let t):
            HStack(alignment: .firstTextBaseline, spacing: 6) { Text("\(n).").foregroundStyle(.secondary); inline(t) }.font(.callout)
        case .quote(let t):
            inline(t).font(.callout).foregroundStyle(.secondary).padding(.leading, 10)
                .overlay(alignment: .leading) { Rectangle().fill(Theme.hairline).frame(width: 2) }
        case .code(let t):
            Text(t).font(.system(size: 12, design: .monospaced)).padding(8).frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.black.opacity(0.25), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        case .rule:
            Divider().opacity(0.5)
        }
    }

    private func headingFont(_ level: Int) -> Font {
        switch level {
        case 1: return Font.title3.weight(.semibold)
        case 2: return Font.headline
        default: return Font.subheadline.weight(.semibold)
        }
    }

    /// Inline formatting (bold, italics, code, links). A line that isn't valid markdown is shown as it is.
    private func inline(_ s: String) -> Text {
        let opts = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        if let a = try? AttributedString(markdown: s, options: opts) { return Text(a) }
        return Text(s)
    }
}
