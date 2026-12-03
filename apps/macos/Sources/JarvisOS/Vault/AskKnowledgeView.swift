// SPDX-License-Identifier: AGPL-3.0-only
// Ask your Knowledge: one question in, an answer written by the local knowledge model from the person's own notes, and the notes it came from.
// Every [1], [2]… in the answer is a link to its source; a source opens in a reader here, and "Open original" opens the file or app it came from.
// Nothing runs until the person asks; the last answer is kept while the app is open.
import AppKit
import JarvisCore
import Observation
import SwiftUI

@MainActor @Observable
final class AskKnowledgeModel {
    static let shared = AskKnowledgeModel()

    var question = ""
    private(set) var asking = false
    private(set) var result: KAAnswer?
    private(set) var error: String?
    private(set) var openSource: KASource?
    private(set) var note: KGNote?
    private(set) var noteBlocks: [KGBlock] = []
    private(set) var noteLoading = false
    private(set) var noteError: String?
    private var task: Task<Void, Never>?
    private var noteTask: Task<Void, Never>?

    func ask(_ bridge: BridgeClient?) {
        let q = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty, !asking else { return }
        guard let bridge else { error = "The local bridge isn't running yet. It starts with the app; try again in a moment."; return }
        task?.cancel(); closeSource()
        asking = true; error = nil; result = nil
        task = Task { [weak self] in
            do {
                let r = try await bridge.knowledgeAsk(q)
                guard let self, !Task.isCancelled else { return }
                self.result = r; self.asking = false
            } catch {
                guard let self, !Task.isCancelled else { return }
                self.error = error.localizedDescription; self.asking = false
            }
        }
    }

    func stop() { task?.cancel(); asking = false }

    func source(_ n: Int) -> KASource? { result?.sources.first { $0.n == n } }

    /// Notes from the knowledge base open in the reader; a note from the Obsidian vault opens in the app that edits it.
    func open(_ s: KASource, bridge: BridgeClient?) {
        if s.origin != "knowledge" { openOriginal(s); return }
        openNote(path: s.path, as: s, bridge: bridge)
    }

    func openNote(path: String, as s: KASource? = nil, bridge: BridgeClient?) {
        noteTask?.cancel()
        openSource = s ?? openSource; note = nil; noteBlocks = []; noteError = nil; noteLoading = true
        guard let bridge else { noteLoading = false; noteError = "The local bridge isn't running."; return }
        noteTask = Task { [weak self] in
            do {
                let n = try await bridge.knowledgeNote(path: path)
                guard let self, !Task.isCancelled else { return }
                self.note = n; self.noteLoading = false
                self.noteBlocks = KGMarkdown.blocks(KGMarkdown.linkWikilinks(n.body, links: n.links))
            } catch {
                guard let self, !Task.isCancelled else { return }
                self.noteLoading = false; self.noteError = error.localizedDescription
            }
        }
    }

    func closeSource() { noteTask?.cancel(); openSource = nil; note = nil; noteBlocks = []; noteError = nil; noteLoading = false }

    // MARK: Originals

    static let appBundles = ["iMessage": "com.apple.MobileSMS", "Messages": "com.apple.MobileSMS", "WhatsApp": "net.whatsapp.WhatsApp",
                             "Apple Notes": "com.apple.Notes", "Photos": "com.apple.Photos", "Obsidian": "md.obsidian"]

    static func originalLabel(_ s: KASource) -> String? {
        if s.kind == "document", s.file != nil { return "Open file" }
        if s.origin == "obsidian" { return "Open note" }
        guard let app = s.app, appBundles[app] != nil else { return s.file != nil ? "Open file" : nil }
        return "Open \(app == "iMessage" ? "Messages" : app)"
    }

    func openOriginal(_ s: KASource) {
        if let f = s.file, s.kind == "document" || s.origin == "obsidian" || s.app == nil {
            let url = URL(fileURLWithPath: f)
            if s.origin == "obsidian", let enc = f.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed),
               let ob = URL(string: "obsidian://open?path=" + enc), NSWorkspace.shared.urlForApplication(toOpen: ob) != nil {
                NSWorkspace.shared.open(ob); return
            }
            NSWorkspace.shared.open(url); return
        }
        if let app = s.app, let id = Self.appBundles[app], let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: id) {
            NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration())
        }
    }

    func reveal(_ s: KASource) {
        guard let f = s.file else { return }
        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: f)])
    }
}

struct AskKnowledgeView: View {
    @Environment(AppModel.self) private var app
    @State private var m = AskKnowledgeModel.shared
    @FocusState private var focused: Bool

    private let examples = ["What plans do I have coming up?", "What did people say about the trip?", "What do my notes say about taxes?"]

    var body: some View {
        HStack(spacing: 0) {
            VStack(spacing: 0) {
                askBar.padding(.horizontal, 20).padding(.top, 10).padding(.bottom, 12)
                ScrollViewReader { proxy in
                    ScrollView {
                        VStack(alignment: .leading, spacing: 16) { content(proxy) }
                            .padding(.horizontal, 20).padding(.bottom, 20).frame(maxWidth: 760, alignment: .leading)
                            .frame(maxWidth: .infinity)
                    }
                }
            }
            if m.openSource != nil {
                reader.frame(width: 380).padding(.vertical, 12).padding(.trailing, 12)
                    .transition(.move(edge: .trailing).combined(with: .opacity))
            }
        }
        .animation(Theme.snappy, value: m.openSource?.id)
        .onAppear { if m.result == nil { focused = true } }
    }

    // MARK: Question

    private var askBar: some View {
        HStack(spacing: 10) {
            Image(systemName: "sparkle.magnifyingglass").foregroundStyle(Theme.accent)
            TextField("Ask your knowledge, e.g. what did Alex say about the move?", text: $m.question)
                .textFieldStyle(.plain).font(.body).focused($focused)
                .onSubmit { m.ask(app.bridge) }
            if m.asking {
                Button("Stop") { m.stop() }.buttonStyle(.glassButton).controlSize(.small)
            } else {
                Button("Ask") { m.ask(app.bridge) }.buttonStyle(.glassProminentButton).controlSize(.small)
                    .disabled(m.question.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 10)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .frame(maxWidth: 760)
    }

    @ViewBuilder private func content(_ proxy: ScrollViewProxy) -> some View {
        if let e = m.error { ErrorStrip(text: e) }
        if m.asking {
            HStack(spacing: 8) { ProgressView().controlSize(.small)
                Text("Searching your notes and writing an answer on this Mac…").font(.callout).foregroundStyle(.secondary) }
                .padding(.top, 4)
        } else if let r = m.result {
            answer(r, proxy)
            if !r.sources.isEmpty {
                Text("SOURCES").font(.caption2.weight(.semibold)).foregroundStyle(.secondary).padding(.top, 4)
                ForEach(r.sources) { s in sourceRow(s, cited: r.cited.contains(s.n)).id(s.n) }
            }
        } else if m.error == nil {
            intro
        }
    }

    private var intro: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Ask your Knowledge").font(.title2.weight(.semibold))
            Text("Questions are answered only from your knowledge base (messages, notes, folders, photos) and your Obsidian vault, by your local model. Every answer shows which notes it came from.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                ForEach(examples, id: \.self) { e in
                    Button(e) { m.question = e; m.ask(app.bridge) }.buttonStyle(.glassButton).controlSize(.small)
                }
            }.padding(.top, 4)
        }.padding(.top, 8)
    }

    @ViewBuilder private func answer(_ r: KAAnswer, _ proxy: ScrollViewProxy) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(r.question).font(.headline)
            if let a = r.answer {
                Text(Self.attributed(KACitations.linked(a, count: r.sources.count)))
                    .font(.body).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    .environment(\.openURL, OpenURLAction { url in
                        if let n = KACitations.number(from: url), let s = m.source(n) {
                            withAnimation(Theme.snappy) { proxy.scrollTo(n, anchor: .center) }
                            m.open(s, bridge: app.bridge); return .handled
                        }
                        if ["http", "https", "mailto"].contains(url.scheme ?? "") { LinkRouter.open(url); return .handled }
                        return .discarded
                    })
                Text("Written by your local model from the notes below. It can be wrong: check the sources.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let p = r.problem { Text(p).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
        }
        .padding(16).frame(maxWidth: .infinity, alignment: .leading)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    static func attributed(_ md: String) -> AttributedString {
        (try? AttributedString(markdown: md, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(md)
    }

    private func icon(_ s: KASource) -> String {
        switch s.kind {
        case "person": "person.crop.circle"; case "group": "person.3"; case "document": "doc.text"
        case "apple_note": "note.text"; case "photos": "photo.on.rectangle"; case "topic": "tag"
        default: s.origin == "obsidian" ? "books.vertical" : "doc.plaintext"
        }
    }

    private func sourceRow(_ s: KASource, cited: Bool) -> some View {
        let selected = m.openSource?.id == s.id
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("\(s.n)").font(.caption.weight(.bold).monospacedDigit())
                    .frame(width: 20, height: 20).background(Circle().fill(cited ? Theme.accent.opacity(0.85) : Color.secondary.opacity(0.25)))
                    .foregroundStyle(cited ? .white : .primary)
                Image(systemName: icon(s)).foregroundStyle(.secondary)
                Text(s.title + (s.heading.map { " › \($0)" } ?? "")).font(.callout.weight(.medium)).lineLimit(1)
                Spacer(minLength: 0)
                Text(s.origin == "obsidian" ? "Obsidian" : (s.app ?? "Knowledge")).font(.caption).foregroundStyle(.secondary)
            }
            if !s.excerpt.isEmpty { Text(s.excerpt).font(.caption).foregroundStyle(.secondary).lineLimit(2) }
            HStack(spacing: 8) {
                if s.origin == "knowledge" { Button("Read note") { m.open(s, bridge: app.bridge) }.buttonStyle(.glassButton) }
                if let label = AskKnowledgeModel.originalLabel(s) { Button(label) { m.openOriginal(s) }.buttonStyle(.glassButton) }
                if s.file != nil { Button("Reveal in Finder") { m.reveal(s) }.buttonStyle(.glassButton) }
            }.controlSize(.small)
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 12, style: .continuous), tint: selected ? Theme.accent.opacity(0.25) : nil)
        .contentShape(Rectangle())
        .onTapGesture { m.open(s, bridge: app.bridge) }
        .accessibilityElement(children: .contain).accessibilityLabel("Source \(s.n): \(s.title)")
    }

    // MARK: Reader

    private var reader: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                if let s = m.openSource { Text("SOURCE \(s.n)").font(.caption2.weight(.semibold)).foregroundStyle(.secondary) }
                Spacer()
                Button { m.closeSource() } label: { Image(systemName: "xmark").font(.system(size: 11, weight: .semibold)) }
                    .buttonStyle(GlassCircleButtonStyle(size: 26)).help("Close").accessibilityLabel("Close source")
            }.padding([.horizontal, .top], 16)
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(m.note?.title ?? m.openSource?.title ?? "").font(.title3.weight(.semibold)).lineLimit(3)
                    if let s = m.openSource, let label = AskKnowledgeModel.originalLabel(s) {
                        Button(label) { m.openOriginal(s) }.buttonStyle(.glassButton).controlSize(.small)
                    }
                    if m.noteLoading { HStack { ProgressView().controlSize(.small); Text("Opening…").font(.callout).foregroundStyle(.secondary) } }
                    if let e = m.noteError { ErrorStrip(text: e) }
                    if m.note != nil { KGNoteBody(blocks: m.noteBlocks) }
                }
                .padding(16).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
            }
        }
        .liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .environment(\.openURL, OpenURLAction { url in
            if let p = KGMarkdown.path(from: url) { m.openNote(path: p, bridge: app.bridge); return .handled }
            if ["http", "https", "mailto"].contains(url.scheme ?? "") { LinkRouter.open(url); return .handled }
            return .discarded
        })
    }
}
