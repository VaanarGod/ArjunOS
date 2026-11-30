import SwiftUI
import AppKit
import JarvisCore

/// YouTube links in the composer: pasting one (or "YouTube video…" in the + menu) fetches the video's transcript through the
/// bridge and shows it as a chip above the composer. Once sent, it rides on that message, and the bridge gives every later
/// answer in the chat the parts of it that fit the model (chat/attachments.py), so it stays context for the whole chat.
extension AppModel {
    func addYouTube(_ link: String, consent: Bool = false) {
        guard YouTubeLink.isVideoLink(link) else { streamError = "That isn't a YouTube video link."; return }
        guard drafts.count < Self.maxAttachments else { streamError = "You can attach up to \(Self.maxAttachments) files to one message."; return }
        guard let client else { streamError = "The local bridge is not running. Open Settings → Diagnostics to restart it."; return }
        var draft = DraftAttachment(name: "YouTube video", bytes: 0, state: .reading)
        draft.progress = "Getting the transcript…"
        drafts.append(draft)
        let id = draft.id
        Task { [weak self] in
            do {
                let t = try await client.youtubeTranscript(url: link, consent: consent)
                self?.updateDraft(id) { $0.name = t.title; $0.bytes = t.text.utf8.count; $0.attachment = t.attachment; $0.state = .ready }
            } catch BridgeError.http(409, _) {
                self?.updateDraft(id) { $0.youtubeLink = link; $0.state = .failed("Getting the transcript contacts youtube.com (captions only, no account).") }
            } catch BridgeError.http(_, let message) {
                self?.updateDraft(id) { $0.state = .failed(message) }
            } catch {
                self?.updateDraft(id) { $0.state = .failed(error.localizedDescription) }
            }
        }
    }

    /// The user pressed "Get transcript": the bridge remembers the one-time OK and fetches it.
    func allowYouTube(draft id: UUID) {
        guard let link = drafts.first(where: { $0.id == id })?.youtubeLink else { return }
        removeDraft(id)
        addYouTube(link, consent: true)
    }

    /// Videos already sent in this chat (shown above the composer as "in this chat").
    var chatVideos: [Attachment] {
        var seen = Set<String>()
        return current.messages.flatMap { $0.attachments ?? [] }.filter { $0.kind == "youtube" && seen.insert($0.name).inserted }
    }
}

enum YouTubePrompt {
    /// Asks for a link (prefilled from the clipboard when it holds one) and adds it.
    @MainActor static func ask(into model: AppModel) {
        let alert = NSAlert()
        alert.messageText = "Add a YouTube video"
        alert.informativeText = "\(AppName.current) reads the video's captions so you can ask about it in this chat."
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.placeholderString = "https://www.youtube.com/watch?v=…"
        if let s = NSPasteboard.general.string(forType: .string), YouTubeLink.isVideoLink(s) { field.stringValue = s.trimmingCharacters(in: .whitespacesAndNewlines) }
        alert.accessoryView = field
        alert.addButton(withTitle: "Add")
        alert.addButton(withTitle: "Cancel")
        alert.window.initialFirstResponder = field
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        model.addYouTube(field.stringValue)
    }
}

/// "Get transcript" on a chip that is waiting for the one-time OK.
struct YouTubeConsentButton: View {
    @Environment(AppModel.self) private var model
    let draft: DraftAttachment
    var body: some View {
        Button("Get transcript") { model.allowYouTube(draft: draft.id) }
            .controlSize(.small).buttonStyle(.borderedProminent)
            .help("Fetches this video's captions from youtube.com. \(AppName.current) remembers your OK; turn it off in Settings → Web search.")
    }
}

/// Small read-only chips for videos already in this chat, so it's clear they are still being used.
struct ChatVideoChips: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let videos = model.chatVideos
        if !videos.isEmpty {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(videos) { v in
                        Label { Text(v.name).lineLimit(1).truncationMode(.middle) } icon: { Image(systemName: "play.rectangle.fill").foregroundStyle(.red) }
                            .font(.caption).padding(.horizontal, 8).padding(.vertical, 4).frame(maxWidth: 260, alignment: .leading)
                            .background(Color.white.opacity(0.06), in: Capsule())
                            .help("\(v.name): in this chat. Each answer uses the parts of its transcript that match your question.")
                    }
                    Text("in this chat").font(.caption2).foregroundStyle(.secondary)
                }
            }
        }
    }
}

extension AppModel {
    func setYouTubeConsent(_ on: Bool) async {
        guard let client else { return }
        if let st = try? await client.updateYouTubeConsent(on) { settings = st }
    }
}

/// Settings → Web search: the one-time OK for YouTube transcripts, and a way to take it back.
struct YouTubeSettingsGroup: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        SettingsGroup("YouTube videos", footer: model.offlineMode ? "Offline mode is on, so YouTube can't be reached."
                      : "Paste a YouTube link in the chat (or use + → YouTube video…) to ask about the video. Only the video's captions are fetched from youtube.com; nothing from your chat is sent.") {
            SettingToggleRow(title: "Read YouTube transcripts", subtitle: "Asked the first time you paste a link.",
                             isOn: Binding(get: { model.settings?.youtubeConsented ?? false }, set: { v in Task { await model.setYouTubeConsent(v) } }))
                .disabled(model.offlineMode || model.settings == nil)
        }
    }
}
