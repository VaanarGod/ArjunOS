import SwiftUI
import AppKit
import UniformTypeIdentifiers
import JarvisCore

// Chat basics: edit a sent message and resend, a different model for one message, and pasting images from the clipboard.
// (Regenerate lives on the answer's action row in ChatScreen.swift.)

/// A message you sent. Hover shows Edit; editing replaces the text and answers again from there (later messages are removed).
struct UserBubble: View {
    @Environment(AppModel.self) private var model
    let message: ChatMessage
    @State private var hovering = false
    @State private var editing = false
    @State private var text = ""
    @FocusState private var editorFocused: Bool

    var body: some View {
        HStack(alignment: .bottom, spacing: 6) {
            Spacer(minLength: 80)
            if editing { editor } else {
                if !model.isStreaming {
                    Button { text = message.content; editing = true; editorFocused = true } label: {
                        Image(systemName: "pencil").font(.caption).foregroundStyle(.secondary).frame(width: 22, height: 22).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain).help("Edit and resend").opacity(hovering ? 1 : 0.5)
                }
                Text(message.content).textSelection(.enabled)
                    .padding(.horizontal, 14).padding(.vertical, 10)
                    .liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous), tint: Theme.accent.opacity(0.35))
            }
        }
        .onHover { hovering = $0 }
        .animation(.easeOut(duration: 0.15), value: hovering)
    }

    private var editor: some View {
        VStack(alignment: .trailing, spacing: 8) {
            TextField("Message", text: $text, axis: .vertical)
                .textFieldStyle(.plain).lineLimit(1...12).focused($editorFocused)
                .padding(.horizontal, 14).padding(.vertical, 10)
                .frame(minWidth: 320, alignment: .leading)
                .liquidGlass(in: RoundedRectangle(cornerRadius: 18, style: .continuous), tint: Theme.accent.opacity(0.2))
                .onSubmit(resend)
            HStack(spacing: 8) {
                Text("Answers after this message will be replaced.").font(.caption).foregroundStyle(.secondary)
                Button("Cancel") { editing = false }.buttonStyle(GlassButtonStyle()).keyboardShortcut(.cancelAction)
                Button("Resend") { resend() }.buttonStyle(GlassButtonStyle(prominent: true))
                    .disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || model.isStreaming)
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

/// "This message only": answer the next message with a different model, without changing the chat's model.
struct OnceModelMenu: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        if let key = model.onceModelKey, let parts = ChatEditing.splitModelKey(key) {
            HStack(spacing: 4) {
                Image(systemName: "arrow.uturn.right.circle").foregroundStyle(Theme.accent)
                Text("Once: \(AppModel.shortModelName(parts.model))").font(.caption).lineLimit(1).truncationMode(.middle)
                Button { model.onceModelKey = nil } label: { Image(systemName: "xmark.circle.fill").font(.caption).foregroundStyle(.secondary) }
                    .buttonStyle(.plain).help("Use the chat's model again")
            }
            .frame(maxWidth: 180).help("The next message is answered by \(parts.model); after that the chat's model is used again.")
        } else if model.chatModels.count > 1 {
            Menu {
                Section("Answer the next message with") {
                    ForEach(model.chatModels.filter { "\($0.endpoint)|\($0.modelID ?? "")" != model.selectedModelKey }) { m in
                        Button(AppModel.shortModelName(m.modelID ?? "")) { model.onceModelKey = "\(m.endpoint)|\(m.modelID ?? "")" }
                    }
                }
            } label: { Image(systemName: "arrow.uturn.right.circle").foregroundStyle(.secondary).frame(width: 22, height: 22).contentShape(Rectangle()) }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                .help("Use a different model for the next message only")
        }
    }
}

/// Reading images and files from the clipboard. Text always wins: when there is text to paste, nothing here takes over.
enum ClipboardPaste {
    static let imageTypes: [NSPasteboard.PasteboardType] = [.png, .tiff, NSPasteboard.PasteboardType(UTType.jpeg.identifier),
                                                             NSPasteboard.PasteboardType(UTType.heic.identifier), NSPasteboard.PasteboardType(UTType.gif.identifier)]

    static func fileURLs(_ pb: NSPasteboard = .general) -> [URL] {
        (pb.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL]) ?? []
    }
    static func imageData(_ pb: NSPasteboard = .general) -> Data? {
        for t in imageTypes { if let d = pb.data(forType: t), !d.isEmpty { return d } }
        return nil
    }
    static func hasImage(_ pb: NSPasteboard = .general) -> Bool { imageData(pb) != nil }

    /// What a ⌘V in the composer should attach instead of pasting text, if anything.
    enum Action: Equatable { case files([URL]), image(Data), text }
    static func action(_ pb: NSPasteboard = .general) -> Action {
        let files = fileURLs(pb)
        if !files.isEmpty { return .files(files) }                                  // copied in Finder: attach the files, not their names
        if let s = pb.string(forType: .string), !s.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return .text }
        if let d = imageData(pb) { return .image(d) }
        return .text
    }

    @MainActor static func pasteImage(into model: AppModel) {
        switch action() {
        case .files(let urls): model.addFiles(urls)
        case .image(let d): model.addPastedImage(d)
        case .text: if let d = imageData() { model.addPastedImage(d) }
        }
    }
}

/// Catches ⌘V while a text field in the chat window is being edited, and attaches a pasted image or Finder files.
/// Plain text paste is left alone.
@MainActor
final class PasteMonitor {
    private var token: Any?
    func install(model: AppModel) {
        guard token == nil else { return }
        token = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak model] e in
            guard let model, e.modifierFlags.intersection(.deviceIndependentFlagsMask) == .command,
                  e.charactersIgnoringModifiers?.lowercased() == "v",
                  model.selection == .chat, e.window?.firstResponder is NSTextView else { return e }
            switch ClipboardPaste.action() {
            case .text:
                if let s = NSPasteboard.general.string(forType: .string), YouTubeLink.isVideoLink(s) { model.addYouTube(s); return nil }   // a bare video link becomes a transcript chip
                return e
            case .files(let urls): model.addFiles(urls); return nil
            case .image(let d): model.addPastedImage(d); return nil
            }
        }
    }
    func remove() { if let token { NSEvent.removeMonitor(token) }; token = nil }
    deinit { if let token { NSEvent.removeMonitor(token) } }
}
