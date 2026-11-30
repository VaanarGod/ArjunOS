import SwiftUI
import AppKit
import JarvisCore

// SPDX-License-Identifier: AGPL-3.0-only
// State behind Knowledge -> Graph: the map's data (kept fresh by a cheap version check), what is selected and its note, search, filters, and the
// commands sent to the web view that draws the map. Everything comes from the local bridge; nothing is written anywhere.

/// What the web page tells the app. Parsed from WebKit's loosely typed message into plain values before it crosses to the main actor.
enum GraphMessage: Sendable {
    case ready
    case select(String?)
    case layout(version: String, positions: [String: [Double]])
    case error(String)
    case focusSearch
}

private struct GraphFilterJS: Encodable {
    var hiddenCategories: [String]
    var tags: [String]
    var origin: String
    var orphans: Bool
    var indexLinks: Bool
}

@MainActor @Observable
final class GraphModel {
    static let shared = GraphModel()                    // one map for the whole app: leaving the tab and coming back is instant

    enum Origin: String, CaseIterable, Identifiable {
        case all, arjunos, yours
        var id: String { rawValue }
        var label: String {
            switch self {
            case .all: return "All notes"
            case .arjunos: return "Made by \(AppName.current)"
            case .yours: return "Written by you"
            }
        }
    }

    // MARK: What the screen shows
    private(set) var meta: KGGraphMeta?
    private(set) var loadError: String?
    private(set) var stale = false                      // the last refresh failed; the map on screen is the last good one
    private(set) var updatedAt: Date?
    var webError: String?                               // the web view could not draw (for example no WebGL)

    private(set) var selectedID: String?
    private(set) var note: KGNote?
    private(set) var noteBlocks: [KGBlock] = []
    private(set) var noteLoading = false
    private(set) var noteError: String?

    var query = ""
    private(set) var hits: [KGSearchHit] = []
    private(set) var searching = false
    private(set) var searchError: String?
    var resultsOpen = false

    private(set) var hiddenCategories: Set<String> = []
    private(set) var activeTags: Set<String> = []
    private(set) var origin: Origin = .all
    private(set) var showOrphans = true
    private(set) var showIndexLinks = false
    private(set) var focusDepth = 0                     // 0 = off; otherwise dim everything farther than this many links from the selected note
    private(set) var labels = true
    private(set) var autoRotate = false
    private(set) var frozen = false
    private(set) var searchFocusToken = 0               // bumps when the page asks for the search field ("/")

    // MARK: Plumbing (not observed)
    @ObservationIgnored private var rawJSON: String?
    @ObservationIgnored private var layout: [String: [Double]] = [:]
    @ObservationIgnored private var sink: (@MainActor (String) -> Void)?
    @ObservationIgnored private var ready = false
    @ObservationIgnored private var sinkToken = 0
    @ObservationIgnored private var bridgeProvider: (@MainActor () -> BridgeClient?)?
    @ObservationIgnored private var searchTask: Task<Void, Never>?
    @ObservationIgnored private var noteTask: Task<Void, Never>?
    @ObservationIgnored private var panelOpen = false
    @ObservationIgnored private var active = true

    var nodeCount: Int { meta?.stats?.notes ?? 0 }
    var hasMap: Bool { rawJSON != nil && nodeCount > 0 }
    var activeFilterCount: Int {
        hiddenCategories.count + activeTags.count + (origin == .all ? 0 : 1) + (showOrphans ? 0 : 1) + (showIndexLinks ? 1 : 0) + (focusDepth > 0 ? 1 : 0)
    }
    var categories: [KGCategory] { meta?.categories ?? [] }
    var tags: [KGTag] { meta?.tags ?? [] }

    func categoryColor(_ name: String) -> Color {
        if let c = categories.first(where: { $0.name == name }) { return Color(kgHex: c.color) }
        return Color(kgHex: "#9AA3B5")
    }

    // MARK: Data

    /// Runs while the Graph screen is showing (the view's `.task` cancels it when the screen goes away): load once, then re-check every few seconds.
    /// The check is one tiny request; the full map is only fetched, and redrawn, when the folder actually changed.
    func run(app: AppModel) async {
        bridgeProvider = { [weak app] in app?.bridge }
        await refresh(force: false)
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(app.windowIdle ? 30 : 5))
            if Task.isCancelled { break }
            if app.windowIdle { continue }              // nobody is looking: don't ask
            await refresh(force: false)
        }
    }

    func refresh(force: Bool) async {
        guard let bridge = bridgeProvider?() else {
            if meta == nil { loadError = "The local bridge isn't running yet. It starts with the app; try again in a moment." }
            return
        }
        do {
            let p = try await bridge.knowledgeGraph(known: force ? nil : meta?.version)
            loadError = nil; stale = false; updatedAt = Date()
            if p.meta.unchanged == true { return }
            meta = p.meta; rawJSON = p.json
            pushLoad(positions: nil)
            pushFilter()
            if selectedID != nil { loadNote(selectedID ?? "", silent: true) }       // the open note may have been edited
        } catch {
            if meta == nil { loadError = error.localizedDescription } else { stale = true }
        }
    }

    // MARK: Selection and the note reader

    /// `fromWeb`: the click happened on the map itself, which already highlighted the note, so it is not told again.
    func select(_ id: String?, fly: Bool, fromWeb: Bool = false) {
        selectedID = id
        panelOpen = id != nil
        noteTask?.cancel()
        if id == nil { note = nil; noteBlocks = []; noteError = nil; noteLoading = false }
        else if let id { loadNote(id, silent: false) }
        if !fromWeb { run("GraphApp.select(\(js(id)), {fly: \(fly), closer: \(fly)})") }
        pushInsets()
        if id != nil { UserDefaults.standard.set(true, forKey: "kgHintSeen") }
    }

    private func loadNote(_ id: String, silent: Bool) {
        noteTask?.cancel()
        if !silent { note = nil; noteBlocks = []; noteError = nil; noteLoading = true }
        guard let bridge = bridgeProvider?() else { noteLoading = false; noteError = "The local bridge isn't running."; return }
        noteTask = Task { [weak self] in
            do {
                let n = try await bridge.knowledgeNote(path: id)
                guard let self, !Task.isCancelled, self.selectedID == id else { return }          // the person already moved on
                self.note = n; self.noteLoading = false; self.noteError = nil
                self.noteBlocks = KGMarkdown.blocks(KGMarkdown.linkWikilinks(n.body, links: n.links))
            } catch {
                guard let self, !Task.isCancelled, self.selectedID == id else { return }
                self.noteLoading = false
                if !silent || self.note == nil { self.noteError = error.localizedDescription }
            }
        }
    }

    /// The note's file, if it is where the map says it is (never a path outside the knowledge folder).
    func fileURL(for path: String) -> URL? {
        guard let root = meta?.root, !root.isEmpty else { return nil }
        let base = URL(fileURLWithPath: root, isDirectory: true).standardizedFileURL
        let url = base.appendingPathComponent(path).standardizedFileURL
        guard url.path.hasPrefix(base.path + "/") else { return nil }
        return url
    }
    func reveal(_ path: String) { if let u = fileURL(for: path) { NSWorkspace.shared.activateFileViewerSelecting([u]) } }

    // MARK: Search

    func queryChanged() {
        searchTask?.cancel()
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if q.isEmpty { hits = []; searching = false; searchError = nil; resultsOpen = false; run("GraphApp.setHighlight(null)"); return }
        resultsOpen = true; searching = true
        searchTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(220))
            guard let self, !Task.isCancelled, let bridge = self.bridgeProvider?() else { return }
            do {
                let r = try await bridge.knowledgeGraphSearch(q)
                guard !Task.isCancelled else { return }
                self.hits = r; self.searching = false; self.searchError = nil
                self.run("GraphApp.setHighlight(\(self.jsArray(r.map { $0.path })))")
            } catch {
                guard !Task.isCancelled else { return }
                self.searching = false; self.searchError = error.localizedDescription
            }
        }
    }
    func clearSearch() { query = ""; queryChanged() }

    // MARK: Filters and view options (explicit setters: each one tells the web view)

    func toggleCategory(_ name: String) { if hiddenCategories.contains(name) { hiddenCategories.remove(name) } else { hiddenCategories.insert(name) }; pushFilter() }
    func isolateCategory(_ name: String) {
        let all = Set(categories.map { $0.name })
        hiddenCategories = hiddenCategories == all.subtracting([name]) ? [] : all.subtracting([name])      // option-click again to bring everything back
        pushFilter()
    }
    func toggleTag(_ tag: String) { if activeTags.contains(tag) { activeTags.remove(tag) } else { activeTags.insert(tag) }; pushFilter() }
    func setOrigin(_ o: Origin) { origin = o; pushFilter() }
    func setShowOrphans(_ on: Bool) { showOrphans = on; pushFilter() }
    func setShowIndexLinks(_ on: Bool) { showIndexLinks = on; pushFilter() }
    func setFocusDepth(_ d: Int) { focusDepth = max(0, min(4, d)); run("GraphApp.setDepth(\(focusDepth))") }
    func resetFilters() {
        hiddenCategories = []; activeTags = []; origin = .all; showOrphans = true; showIndexLinks = false; focusDepth = 0
        pushFilter(); run("GraphApp.setDepth(0)")
    }
    func setLabels(_ on: Bool) { labels = on; pushOptions() }
    func setAutoRotate(_ on: Bool) { autoRotate = on; pushOptions() }
    func setFrozen(_ on: Bool) { frozen = on; pushOptions() }
    func resetView() { run("GraphApp.resetView()") }
    func zoom(_ factor: Double) { run("GraphApp.zoom(\(factor))") }

    /// The window is hidden or covered, or another screen is showing: stop drawing entirely.
    func setActive(_ on: Bool) { active = on; run("GraphApp.setActive(\(on))") }
    func requestSearchFocus() { searchFocusToken += 1 }

    // MARK: The web view

    /// Each web view gets a token. Only the view that currently owns the channel can release it, so an old view being torn down
    /// after its replacement was created cannot cut the new one off.
    func attach(_ sink: @escaping @MainActor (String) -> Void) -> Int {
        sinkToken += 1; self.sink = sink; ready = false
        let token = sinkToken
        Task { [weak self] in                                   // a page that never says "ready" must become a message, not a blank screen
            try? await Task.sleep(for: .seconds(12))
            guard let self, self.sinkToken == token, self.sink != nil, !self.ready, self.webError == nil else { return }
            self.webError = "The map didn't start. Switch to another tab and back, or restart the app."
        }
        return sinkToken
    }
    func detach(token: Int) { if token == sinkToken { sink = nil; ready = false } }
    /// The page is being (re)loaded: wait for its "ready" before sending anything.
    func pageReloading() { ready = false }

    func handle(_ m: GraphMessage) {
        switch m {
        case .ready: ready = true; webError = nil; replay()
        case .select(let id): select(id, fly: false, fromWeb: true)
        case .layout(_, let positions): layout = positions
        case .error(let msg): webError = msg
        case .focusSearch: requestSearchFocus()
        }
    }

    /// A fresh page knows nothing: hand it everything the screen currently shows (including where notes sat last time, so it opens already settled).
    private func replay() {
        pushOptions(); pushInsets()
        if rawJSON != nil { pushLoad(positions: layout.isEmpty ? nil : layout) }
        pushFilter()
        if !query.trimmingCharacters(in: .whitespaces).isEmpty, !hits.isEmpty { run("GraphApp.setHighlight(\(jsArray(hits.map { $0.path })))") }
        if focusDepth > 0 { run("GraphApp.setDepth(\(focusDepth))") }
        if let id = selectedID { run("GraphApp.select(\(js(id)), {fly: false})") }
        run("GraphApp.setActive(\(active))")
    }

    private func pushLoad(positions: [String: [Double]]?) {
        guard let raw = rawJSON else { return }
        var pos = "null"
        if let positions, let d = try? JSONEncoder().encode(positions), let s = String(data: d, encoding: .utf8) { pos = s }
        run("GraphApp.load(\(raw), \(pos))")
    }

    private func pushFilter() {
        let f = GraphFilterJS(hiddenCategories: Array(hiddenCategories), tags: Array(activeTags), origin: origin.rawValue, orphans: showOrphans, indexLinks: showIndexLinks)
        if let d = try? JSONEncoder().encode(f), let s = String(data: d, encoding: .utf8) { run("GraphApp.setFilter(\(s))") }
    }

    private func pushOptions() {
        let reduce = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        let low = ProcessInfo.processInfo.isLowPowerModeEnabled
        run("GraphApp.setOptions({labels: \(labels), autoRotate: \(autoRotate), frozen: \(frozen), reduceMotion: \(reduce), lowPower: \(low)})")
    }

    /// Keep the map centred in the part of the screen the note reader and the search bar leave free.
    private func pushInsets() { run("GraphApp.setInsets({r: \(panelOpen ? 404 : 0), t: 70})") }

    private func run(_ script: String) { if ready, let sink { sink(script) } }

    private func js(_ s: String?) -> String {
        guard let s, let d = try? JSONEncoder().encode(s), let out = String(data: d, encoding: .utf8) else { return "null" }
        return out
    }
    private func jsArray(_ a: [String]) -> String {
        guard let d = try? JSONEncoder().encode(a), let out = String(data: d, encoding: .utf8) else { return "[]" }
        return out
    }
}

extension Color {
    /// "#RRGGBB" (the colours the bridge assigns to folders).
    init(kgHex hex: String) {
        let s = hex.hasPrefix("#") ? String(hex.dropFirst()) : hex
        var v: UInt64 = 0
        Scanner(string: s).scanHexInt64(&v)
        self.init(red: Double((v >> 16) & 255) / 255, green: Double((v >> 8) & 255) / 255, blue: Double(v & 255) / 255)
    }
}
