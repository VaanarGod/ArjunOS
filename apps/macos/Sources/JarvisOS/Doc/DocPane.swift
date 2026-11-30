import SwiftUI
import AppKit
import JarvisCore

/// The Doc pane beside the chat: a Markdown document you and the model write in together.
struct DocPane: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        let doc = model.doc
        @Bindable var d = doc
        VStack(spacing: 8) {
            HStack(spacing: 8) {
                Image(systemName: "doc.text").foregroundStyle(.secondary)
                Text(doc.title).font(.system(size: 13, weight: .semibold)).lineLimit(1).truncationMode(.middle)
                if doc.aiEditing { ProgressView().controlSize(.mini); Text("Writing…").font(.caption).foregroundStyle(.secondary) }
                Spacer(minLength: 6)
                if doc.beforeAI != nil && !doc.aiEditing {
                    Button("Undo AI edit") { doc.undoAIEdit() }.buttonStyle(GlassButtonStyle()).controlSize(.small)
                }
                if !doc.isRich {
                    Picker("", selection: $d.preview) { Text("Edit").tag(false); Text("Preview").tag(true) }
                        .pickerStyle(.segmented).labelsHidden().frame(width: 130)
                }
                Menu {
                    Button("New document") { doc.newDocument() }
                    Button("Open… (.md, .txt, .docx, .rtf)") { doc.openFile() }
                    Button("Save as…") { doc.saveAs() }
                    Button("Show in Finder") { doc.revealInFinder() }.disabled(doc.fileURL == nil && doc.text.isEmpty)
                    Divider()
                    Toggle("Let the AI read and edit this document", isOn: $d.shareWithAI)
                } label: { Image(systemName: "ellipsis.circle") }
                    .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                Button { doc.toggle(closing: model.browser) } label: { Image(systemName: "xmark") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).help("Close the document (it is saved)")
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
            .liquidGlass(in: RoundedRectangle(cornerRadius: 14, style: .continuous))

            ZStack(alignment: .top) {
                DocEditor(doc: doc).opacity(doc.preview && !doc.isRich ? 0 : 1)
                if doc.preview && !doc.isRich {
                    ScrollView {
                        if doc.text.isEmpty { Text("Nothing here yet.").foregroundStyle(.secondary).padding(16) }
                        else { RichText(key: "doc-preview", markdown: doc.text).padding(16).frame(maxWidth: .infinity, alignment: .leading) }
                    }
                }
                if doc.text.isEmpty && !doc.preview {
                    Text(doc.shareWithAI ? "Start typing, or ask in the chat: \"Write a one-page plan for…\"" : "Start typing.")
                        .foregroundStyle(.tertiary).padding(.top, 18).padding(.horizontal, 20).frame(maxWidth: .infinity, alignment: .leading)
                        .allowsHitTesting(false)
                }
                if let n = doc.notice {
                    HStack { Text(n).font(.caption); Spacer(); Button("OK") { doc.notice = nil }.buttonStyle(.plain) }
                        .padding(10).liquidGlass(in: RoundedRectangle(cornerRadius: 10)).padding(10)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(Theme.hairline))

            HStack {
                Text(doc.shareWithAI ? "The AI sees this document with each message and can edit it." : "The AI can't see this document.")
                Spacer()
                Text(doc.fileURL.map { $0.deletingLastPathComponent().lastPathComponent } ?? "Not saved yet")
            }
            .font(.caption2).foregroundStyle(.secondary).padding(.horizontal, 6)
        }
        .onDisappear { doc.saveNow() }
    }
}

/// A plain-text Markdown editor. An NSTextView, because the model's edits must go into its storage directly
/// (keeping the person's cursor and undo) rather than replacing the whole string as a SwiftUI TextEditor would.
struct DocEditor: NSViewRepresentable {
    let doc: DocModel
    static let attributes: [NSAttributedString.Key: Any] = [
        .font: NSFont.monospacedSystemFont(ofSize: 13.5, weight: .regular),
        .foregroundColor: NSColor.labelColor,
    ]

    func makeCoordinator() -> Coordinator { Coordinator(doc: doc) }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        scroll.drawsBackground = false
        guard let tv = scroll.documentView as? NSTextView else { return scroll }
        tv.allowsUndo = true
        tv.isAutomaticQuoteSubstitutionEnabled = false
        tv.isAutomaticDashSubstitutionEnabled = false
        tv.textContainerInset = NSSize(width: 14, height: 14)
        Self.style(tv, rich: doc.isRich)
        tv.textStorage?.setAttributedString(doc.contentForEditor)
        tv.delegate = context.coordinator
        tv.textStorage?.delegate = context.coordinator
        doc.textView = tv
        return scroll
    }

    /// Markdown/text: monospaced on the pane's glass. Word/RTF: the file's own formatting on a white page, like Pages.
    static func style(_ tv: NSTextView, rich: Bool) {
        tv.isRichText = rich
        tv.importsGraphics = false
        tv.drawsBackground = rich
        tv.backgroundColor = rich ? .white : .clear
        tv.insertionPointColor = rich ? .black : .labelColor
        if !rich { tv.typingAttributes = attributes }
        tv.enclosingScrollView?.drawsBackground = rich
        tv.enclosingScrollView?.backgroundColor = rich ? .white : .clear
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        guard let tv = scroll.documentView as? NSTextView else { return }
        if doc.textView !== tv { doc.textView = tv }
    }

    final class Coordinator: NSObject, NSTextViewDelegate, NSTextStorageDelegate {
        let doc: DocModel
        init(doc: DocModel) { self.doc = doc }
        func textDidChange(_ n: Notification) {
            guard let tv = n.object as? NSTextView else { return }
            let s = tv.string
            MainActor.assumeIsolated { doc.textDidChange(s) }
        }
        func textStorage(_ storage: NSTextStorage, didProcessEditing mask: NSTextStorageEditActions, range: NSRange, changeInLength delta: Int) {
            guard mask.contains(.editedCharacters) else { return }
            MainActor.assumeIsolated { doc.storageEdited(range: range, delta: delta) }
        }
    }
}

/// Classic design: the round "Doc" button next to the browser globe.
struct DocToggleButton: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let open = model.doc.isOpen && !model.browser.isOpen
        Button { model.doc.toggle(closing: model.browser) } label: {
            Image(systemName: open ? "sidebar.right" : "doc.text").font(.system(size: 14, weight: .medium)).contentTransition(.symbolEffect(.replace))
        }
        .buttonStyle(GlassCircleButtonStyle(size: 34)).help(open ? "Hide the document" : "Open a document beside the chat that you and the AI write together")
    }
}

/// Dark design: the "Doc" pill next to the Browser pill.
struct DarkDocButton: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let open = model.doc.isOpen && !model.browser.isOpen
        Button { model.doc.toggle(closing: model.browser) } label: {
            HStack(spacing: 5) {
                Image(systemName: open ? "sidebar.right" : "doc.text").font(.system(size: 11))
                Text("Doc")
            }
            .font(.system(size: 12)).foregroundStyle(open ? DarkPalette.text : DarkPalette.pillText)
            .padding(.horizontal, 10).padding(.vertical, 3)
            .background(Capsule().fill(open ? DarkPalette.itemOn : .clear))
            .overlay(Capsule().strokeBorder(DarkPalette.border))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain).help(open ? "Hide the document" : "Open a document beside the chat that you and the AI write together")
    }
}
