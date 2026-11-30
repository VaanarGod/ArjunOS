import SwiftUI
import AppKit
import UniformTypeIdentifiers
import JarvisCore

/// The document open in the Doc pane beside the chat. The person types in it; while "AI can edit" is on, each chat
/// message carries the document and the model's edit blocks (see `DocEdits`) are written into it as they stream in.
/// Edits go straight into the text view's storage, so the person's cursor and typing elsewhere are left alone.
/// New documents are Markdown, saved automatically to ~/Documents/ArjunOS Docs. Existing .md, .txt, .docx and .rtf files
/// can be opened and are saved back in place; Word and RTF files keep their formatting (the model edits their text, and new
/// text takes the formatting of the text around it). The first save of a Word/RTF file keeps a copy of the original.
@MainActor @Observable
final class DocModel {
    var isOpen = false
    var shareWithAI = true { didSet { UserDefaults.standard.set(shareWithAI, forKey: "docShareWithAI") } }
    var preview = false
    private(set) var text = ""
    private(set) var fileURL: URL?
    var notice: String?
    /// The model is writing into the document right now.
    private(set) var aiEditing = false
    /// The document as it was before the last reply changed it, for "Undo AI edit".
    private(set) var beforeAI: String?
    @ObservationIgnored private var beforeAIRich: NSAttributedString?
    /// The formatted content of a .docx/.rtf while no text view holds it.
    @ObservationIgnored private var rich: NSAttributedString?
    @ObservationIgnored private var originalsKept: Set<String> = []
    @ObservationIgnored weak var textView: NSTextView?
    @ObservationIgnored private var saveTask: Task<Void, Never>?
    @ObservationIgnored private var applied = 0                       // finished blocks already written
    @ObservationIgnored private var active: (start: Int, length: Int)? // where the block now streaming is being written
    @ObservationIgnored private var failed = 0
    @ObservationIgnored private var changed = 0
    @ObservationIgnored private var writing = false                    // our own storage edits, not the person's
    @ObservationIgnored private var replyActive = false

    static var folder: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("ArjunOS Docs", isDirectory: true)
    }

    init() {
        shareWithAI = UserDefaults.standard.object(forKey: "docShareWithAI") as? Bool ?? true
        if let p = UserDefaults.standard.string(forKey: "docLastPath"), FileManager.default.fileExists(atPath: p) {
            _ = load(URL(fileURLWithPath: p))
        }
    }

    var title: String { fileURL?.deletingPathExtension().lastPathComponent ?? "Untitled" }
    /// A Word or RTF file: shown and saved with its formatting, no Markdown preview.
    var isRich: Bool { Self.richKind(fileURL) != nil }
    static func richKind(_ u: URL?) -> NSAttributedString.DocumentType? {
        switch u?.pathExtension.lowercased() { case "docx": .officeOpenXML; case "rtf": .rtf; default: nil }
    }
    static let openableTypes: [UTType] = ["md", "markdown", "txt", "docx", "rtf"].compactMap { UTType(filenameExtension: $0) } + [.plainText]
    /// Send the document with the next chat message.
    var wantsContext: Bool { isOpen && shareWithAI }

    // MARK: pane

    func toggle(closing browser: BrowserModel) {
        if isOpen && !browser.isOpen { withAnimation(Theme.gentle) { isOpen = false }; return }
        if browser.isOpen { browser.toggle() }                           // one pane beside the chat at a time
        withAnimation(Theme.gentle) { isOpen = true }
    }

    func newDocument() {
        saveNow()
        fileURL = nil; beforeAI = nil; beforeAIRich = nil; rich = nil; setText(""); preview = false
        UserDefaults.standard.removeObject(forKey: "docLastPath")
    }

    func openFile() {
        let p = NSOpenPanel()
        p.allowedContentTypes = Self.openableTypes
        p.directoryURL = fileURL?.deletingLastPathComponent() ?? Self.folder
        guard p.runModal() == .OK, let u = p.url else { return }
        saveNow()
        if load(u) { preview = false; UserDefaults.standard.set(u.path, forKey: "docLastPath") }
        else { notice = "Couldn't open \(u.lastPathComponent). Pick a .md, .txt, .docx or .rtf file." }
    }

    /// Reads a file into the editor; Word and RTF keep their formatting.
    private func load(_ u: URL) -> Bool {
        if let kind = Self.richKind(u) {
            guard let a = try? NSAttributedString(url: u, options: [.documentType: kind], documentAttributes: nil) else { return false }
            fileURL = u; beforeAI = nil; beforeAIRich = nil
            setAttributed(a)
            return true
        }
        guard let t = (try? String(contentsOf: u, encoding: .utf8)) ?? (try? String(contentsOf: u, encoding: .isoLatin1)) else { return false }
        fileURL = u; beforeAI = nil; beforeAIRich = nil; rich = nil
        setText(t)
        return true
    }

    func saveAs() {
        let p = NSSavePanel()
        let ext = isRich ? (fileURL?.pathExtension.lowercased() ?? "docx") : (fileURL?.pathExtension.lowercased() == "txt" ? "txt" : "md")
        p.allowedContentTypes = [UTType(filenameExtension: ext) ?? .plainText]
        p.directoryURL = fileURL?.deletingLastPathComponent() ?? Self.folder
        p.nameFieldStringValue = title + "." + ext
        guard p.runModal() == .OK, let u = p.url else { return }
        fileURL = u; saveNow()
    }

    func revealInFinder() {
        saveNow()
        if let u = fileURL { NSWorkspace.shared.activateFileViewerSelecting([u]) }
    }

    func undoAIEdit() {
        guard let b = beforeAI else { return }
        if let r = beforeAIRich { setAttributed(r) } else { setText(b) }
        beforeAI = nil; beforeAIRich = nil; scheduleSave()
    }

    // MARK: the person typing

    func textDidChange(_ s: String) { text = s; scheduleSave() }

    /// Keeps the spot the model is writing to in step with typing that happens before it.
    func storageEdited(range: NSRange, delta: Int) {
        guard !writing, delta != 0, var a = active else { return }
        if range.location <= a.start { a.start = max(0, a.start + delta) }
        else if range.location < a.start + a.length { a.length = max(0, a.length + delta) }
        active = a
    }

    // MARK: the model writing

    /// Called when a reply starts that carries the document.
    func beginReply() {
        applied = 0; active = nil; failed = 0; changed = 0; replyActive = true
        beforeAI = nil; beforeAIRich = nil
    }

    /// Called with the whole reply so far, a few times a second while it streams.
    func stream(_ reply: String) {
        guard replyActive, reply.contains(DocEdits.searchMarker) else { return }
        let blocks = DocEdits.parse(reply)
        while applied < blocks.count {
            let b = blocks[applied]
            if active == nil {
                guard let r = DocEdits.locate(b.search, in: currentText) else {
                    if b.complete { failed += 1; applied += 1; continue } else { return }
                }
                if beforeAI == nil {
                    beforeAI = currentText
                    if isRich { beforeAIRich = textView?.textStorage.map { NSAttributedString(attributedString: $0) } ?? rich }
                }
                var start = r.location, length = r.length
                if b.search.isEmpty, start > 0, !currentText.hasSuffix("\n") {      // appending: start on a new line
                    write("\n", at: NSRange(location: start, length: 0)); start += 1; length = 0
                }
                active = (start, length)
                aiEditing = true
            }
            guard let a = active else { return }
            let ns = currentText as NSString
            let range = NSRange(location: min(a.start, ns.length), length: min(a.length, max(0, ns.length - min(a.start, ns.length))))
            if ns.substring(with: range) != b.replace { write(b.replace, at: range) }
            active = (range.location, (b.replace as NSString).length)
            if b.complete { active = nil; applied += 1; changed += 1 } else { return }
        }
    }

    /// Called when the reply ends. Returns a line for the chat, or nil when the reply didn't touch the document.
    func finishReply() -> String? {
        guard replyActive else { return nil }
        replyActive = false; active = nil; aiEditing = false
        if changed > 0 { scheduleSave() }
        if changed == 0 && failed == 0 { return nil }
        var s = changed > 0 ? "✎ Edited **\(title)** (\(changed) change\(changed == 1 ? "" : "s"))." : ""
        if failed > 0 { s += (s.isEmpty ? "" : " ") + "I couldn't find \(failed == 1 ? "one passage" : "\(failed) passages") I meant to change, so \(failed == 1 ? "it was" : "they were") left as is." }
        return s
    }

    // MARK: storage

    private var currentText: String { textView?.string ?? text }

    private func write(_ s: String, at range: NSRange) {
        writing = true; defer { writing = false }
        if let tv = textView, let storage = tv.textStorage {
            let sel = tv.selectedRanges
            storage.beginEditing()
            var attrs = DocEditor.attributes
            if isRich, storage.length > 0 {                                // new words look like the words around them
                attrs = storage.attributes(at: max(0, min(range.location > 0 ? range.location - 1 : 0, storage.length - 1)), effectiveRange: nil)
            }
            storage.replaceCharacters(in: range, with: NSAttributedString(string: s, attributes: attrs))
            storage.endEditing()
            let delta = (s as NSString).length - range.length
            tv.selectedRanges = sel.map { v in                              // the person's cursor stays on the text it was on
                var r = v.rangeValue
                if r.location >= range.location + range.length { r.location += delta }
                return NSValue(range: NSRange(location: min(r.location, storage.length), length: min(r.length, storage.length - min(r.location, storage.length))))
            }
            text = storage.string
            tv.undoManager?.removeAllActions(withTarget: tv)                // its undo steps would no longer line up with the text
            tv.undoManager?.removeAllActions(withTarget: storage)
        } else if let r = rich {
            let m = NSMutableAttributedString(attributedString: r)
            let attrs = m.length > 0 ? m.attributes(at: max(0, min(range.location, m.length - 1)), effectiveRange: nil) : [:]
            m.replaceCharacters(in: range, with: NSAttributedString(string: s, attributes: attrs))
            rich = m; text = m.string
        } else {
            text = (text as NSString).replacingCharacters(in: range, with: s)
        }
    }

    private func setText(_ s: String) {
        writing = true; defer { writing = false }
        text = s
        rich = nil
        if let tv = textView {
            DocEditor.style(tv, rich: false)
            tv.string = s; tv.textStorage?.setAttributes(DocEditor.attributes, range: NSRange(location: 0, length: (s as NSString).length))
        }
    }

    private func setAttributed(_ a: NSAttributedString) {
        writing = true; defer { writing = false }
        rich = a; text = a.string
        if let tv = textView { DocEditor.style(tv, rich: true); tv.textStorage?.setAttributedString(a) }
    }

    /// What the editor should hold when it is (re)created.
    var contentForEditor: NSAttributedString {
        if let r = rich { return r }
        return NSAttributedString(string: text, attributes: DocEditor.attributes)
    }

    private func scheduleSave() {
        saveTask?.cancel()
        saveTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 800_000_000)
            guard !Task.isCancelled else { return }
            self?.saveNow()
        }
    }

    func saveNow() {
        saveTask?.cancel(); saveTask = nil
        guard !text.isEmpty || fileURL != nil else { return }
        do {
            if fileURL == nil {
                try FileManager.default.createDirectory(at: Self.folder, withIntermediateDirectories: true)
                fileURL = Self.unusedURL(for: Self.suggestedName(text))
            }
            guard let u = fileURL else { return }
            if let kind = Self.richKind(u) {
                let a: NSAttributedString = textView?.textStorage.map { NSAttributedString(attributedString: $0) } ?? rich ?? NSAttributedString(string: text)
                rich = a
                keepOriginal(u)
                let data = try a.data(from: NSRange(location: 0, length: a.length), documentAttributes: [.documentType: kind])
                try data.write(to: u, options: .atomic)
            } else {
                try text.write(to: u, atomically: true, encoding: .utf8)
            }
            UserDefaults.standard.set(u.path, forKey: "docLastPath")
        } catch { notice = "Couldn't save: \(error.localizedDescription)" }
    }

    /// Word/RTF saving keeps text and common formatting but not everything Word can do, so the file as it was
    /// before ArjunOS first saved it is kept in ~/Documents/ArjunOS Docs/Originals.
    private func keepOriginal(_ u: URL) {
        guard !originalsKept.contains(u.path), FileManager.default.fileExists(atPath: u.path) else { return }
        originalsKept.insert(u.path)
        let dir = Self.folder.appendingPathComponent("Originals", isDirectory: true)
        let stamp = Date().formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false)).replacingOccurrences(of: ":", with: "-")
        let dest = dir.appendingPathComponent("\(u.deletingPathExtension().lastPathComponent) (\(stamp)).\(u.pathExtension)")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try? FileManager.default.copyItem(at: u, to: dest)
    }

    /// The first heading or line, made safe for a file name.
    static func suggestedName(_ text: String) -> String {
        let first = text.split(separator: "\n").first.map(String.init) ?? ""
        let cleaned = first.replacingOccurrences(of: "^#+\\s*", with: "", options: .regularExpression)
            .components(separatedBy: CharacterSet(charactersIn: "/\\:*?\"<>|")).joined()
            .trimmingCharacters(in: .whitespaces)
        return cleaned.isEmpty ? "Untitled" : String(cleaned.prefix(60))
    }

    static func unusedURL(for name: String) -> URL {
        var u = folder.appendingPathComponent(name + ".md"), n = 2
        while FileManager.default.fileExists(atPath: u.path) { u = folder.appendingPathComponent("\(name) \(n).md"); n += 1 }
        return u
    }
}
