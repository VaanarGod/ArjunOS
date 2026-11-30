import SwiftUI
import AppKit
import JarvisCore

/// Every settings page. Each feature has its own page; the list on the left jumps between them.
enum SettingsSection: String, CaseIterable, Identifiable {
    case profile, general, floating
    case appearance                           // Classic (Liquid Glass) or Dark (Desk × Control room)
    case webSearch, browser, computer, files, terminal
    case memory, obsidian, knowledgeSources
    case knowledge                            // one page: Obsidian + Knowledge sources
    case privacy, downloads, diagnostics
    case learning                             // Odysseus feature: automatic memory and self-improving skills
    case remoteAccess                         // Odysseus feature: chat from a paired phone
    case tailscale                            // Tailscale status, start at launch, diagnostics and an approved command panel
    case cloudModels                          // Odysseus feature: hosted models with your own API key
    case systemPrompt, learnedProfile, whatsapp, execution, subscriptions, wakePhrase   // agent studio (Hermes / Dodaios features)
    case about                                // version of the app and the bridge
    case voice                                // speech engines, Kokoro / Piper voices and the voice picker (Voice/VoiceSettingsPage.swift)

    var id: String { rawValue }

    var title: String {
        switch self {
        case .profile: "Profile"; case .general: "General"; case .floating: "Floating assistant"
        case .appearance: "Appearance"
        case .webSearch: "Web search"; case .browser: "Browser"; case .computer: "Computer use"; case .files: "Files"; case .terminal: "Terminal"
        case .memory: "Memory & learning"; case .obsidian: "Obsidian"; case .knowledgeSources: "Knowledge sources"; case .knowledge: "Knowledge"
        case .systemPrompt: "System prompt"; case .learnedProfile: "Learned profile"; case .whatsapp: "WhatsApp"; case .execution: "Where commands run"
        case .subscriptions: "Subscriptions"; case .wakePhrase: "Wake phrase"
        case .about: "About"
        case .voice: "Voice"
        case .learning: "Learning"; case .remoteAccess: "Remote access"; case .tailscale: "Tailscale"; case .cloudModels: "Cloud models & subscriptions"; case .privacy: "Privacy"; case .downloads: "Downloads"; case .diagnostics: "Diagnostics & system"
        }
    }
    var subtitle: String {
        switch self {
        case .profile: "Who you are and how you like answers. Used as context in every chat."
        case .general: "Name your assistant."
        case .floating: "The pet and the mini chat that float above your other windows."
        case .appearance: "Choose how the main window looks. Only the look changes; your chats and settings stay as they are."
        case .webSearch: "When \(AppName.current) may look things up online, and how much."
        case .browser: "Let your local model read the page you have open."
        case .computer: "Let your local model operate the browser and your Mac, one checked step at a time."
        case .files: "Create files, and let the model read any file or folder you attach or name."
        case .terminal: "Run a few safe commands, only after you approve each one: on this Mac, in Docker or over SSH."
        case .memory: "Notes \(AppName.current) keeps about you, what it learns on its own, and the profile it learned from your chats."
        case .obsidian: "Connect a vault so the model can search and add notes."
        case .knowledge: "Your Obsidian vault, and which messages, notes and folders your personal knowledge base may read."
        case .knowledgeSources: "Which messages, notes and folders your personal knowledge base may read, and when."
        case .learning: "Remember facts about you automatically and learn skills that get better with use."
        case .remoteAccess: "Chat with \(AppName.current) from your phone over home Wi-Fi or Tailscale."
        case .tailscale: "Reach this Mac from your iPhone anywhere: status, start at launch, diagnostics and setup commands."
        case .cloudModels: "Optional hosted models with your own API key, or your Claude / ChatGPT subscription."
        case .privacy: "Keep everything on this Mac."
        case .downloads: "Models and tools \(AppName.current) downloaded for you, with your consent. Delete any of them here."
        case .diagnostics: "The local bridge, engines, MCP servers, logs, your Python setup and where data lives."
        case .systemPrompt: "The assistant's standing instructions, and the project files that shape every chat."
        case .learnedProfile: "What \(AppName.current) has learned about how you like to work. See, correct or remove any of it."
        case .whatsapp: "Chat with \(AppName.current) from WhatsApp, with the same memory. Off until you set it up."
        case .execution: "This Mac, Docker or SSH, and multi-tool scripts."
        case .subscriptions: "Use your Claude or ChatGPT subscription through the Claude Code or Codex app you already signed in to."
        case .wakePhrase: "Say your own wake phrase, then talk hands-free. On-device only."
        case .about: "Which version of ArjunOS is running."
        case .voice: "Speech to text, and the voice that reads answers aloud on this Mac and on your iPhone."
        }
    }
    var symbol: String {
        switch self {
        case .profile: "person.crop.circle.fill"; case .general: "slider.horizontal.3"; case .floating: "pawprint.fill"
        case .appearance: "paintbrush.fill"
        case .webSearch: "magnifyingglass"; case .browser: "globe"; case .computer: "cursorarrow.rays"; case .files: "doc.fill"; case .terminal: "terminal.fill"
        case .memory: "brain"; case .obsidian: "books.vertical.fill"; case .knowledgeSources: "tray.full.fill"; case .knowledge: "books.vertical.fill"
        case .systemPrompt: "text.quote"; case .learnedProfile: "person.text.rectangle"; case .whatsapp: "message.fill"; case .execution: "shippingbox.fill"
        case .subscriptions: "key.horizontal.fill"; case .wakePhrase: "waveform.badge.mic"
        case .about: "info.circle.fill"
        case .voice: "speaker.wave.2.fill"
        case .learning: "graduationcap.fill"; case .remoteAccess: "iphone.radiowaves.left.and.right"; case .tailscale: "point.3.connected.trianglepath.dotted"; case .cloudModels: "cloud.fill"; case .privacy: "lock.fill"; case .downloads: "arrow.down.circle.fill"; case .diagnostics: "stethoscope"
        }
    }
    var tint: Color {
        switch self {
        case .profile: .teal; case .general: .gray; case .floating: .pink
        case .appearance: .blue
        case .webSearch: .blue; case .browser: .cyan; case .computer: .orange; case .files: .orange; case .terminal: .green
        case .memory: .purple; case .obsidian: .indigo; case .knowledgeSources: .brown; case .knowledge: .indigo
        case .systemPrompt: .indigo; case .learnedProfile: .teal; case .whatsapp: .green; case .execution: .gray; case .subscriptions: .orange; case .wakePhrase: .pink
        case .about: .gray
        case .voice: .purple
        case .learning: .purple; case .remoteAccess: .teal; case .tailscale: .blue; case .cloudModels: .indigo; case .privacy: .mint; case .downloads: .blue; case .diagnostics: .red
        }
    }

    /// The headings in the list on the left. Merged pages (see `canonical`) are not listed on their own.
    static let groups: [(title: String, items: [SettingsSection])] = [
        ("Assistant", [.profile, .general, .appearance, .floating, .systemPrompt, .voice, .wakePhrase]),
        ("Abilities", [.webSearch, .browser, .computer, .files, .terminal]),
        ("Knowledge", [.memory, .knowledge]),
        ("App", [.cloudModels, .remoteAccess, .tailscale, .whatsapp, .privacy, .downloads, .diagnostics, .about]),
    ]

    /// The page that shows this section. Merged pages live as sections of another page:
    /// Terminal backends → Terminal, Subscriptions → Cloud models, Learning and Learned profile → Memory, Obsidian and Knowledge sources → Knowledge.
    var canonical: SettingsSection {
        switch self {
        case .execution: .terminal
        case .subscriptions: .cloudModels
        case .learning, .learnedProfile: .memory
        case .obsidian, .knowledgeSources: .knowledge
        default: self
        }
    }
}

struct SettingsView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        @Bindable var m = model
        HStack(spacing: 0) {
            SettingsList(selection: Binding(get: { model.settingsSection.canonical }, set: { m.settingsSection = $0 }))
                .frame(width: 228)
            Rectangle().fill(Theme.hairline).frame(width: 1).padding(.vertical, 14)
            page
                .id(model.settingsSection.canonical)
                .transition(.opacity)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .animation(.smooth(duration: 0.2), value: model.settingsSection.canonical)
        .onChange(of: m.assistantName) { _, _ in model.saveSettings() }
        .onChange(of: m.offlineMode) { _, _ in model.saveSettings() }
        .onChange(of: m.pythonPath) { _, _ in model.saveSettings() }
        .task { await model.refreshSettings(); await model.refreshHealth(); await model.refreshShell() }
    }

    @ViewBuilder private var page: some View {
        switch model.settingsSection.canonical {
        case .profile: ProfileSettingsPage()
        case .general: GeneralSettingsPage()
        case .floating: FloatingSettingsPage()
        case .appearance: AppearanceSettingsPage()
        case .webSearch: WebSearchSettingsPage()
        case .browser: BrowserSettingsPage()
        case .computer: ComputerSettingsPage()
        case .files: FilesSettingsPage()
        case .terminal: TerminalSettingsPage()
        case .memory: MemorySettingsPage()
        case .obsidian: ObsidianSettingsPage()
        case .knowledgeSources: KnowledgeSourcesPage()
        case .knowledge: KnowledgeSettingsPage()
        case .learning: LearningSettingsPage()
        case .remoteAccess: RemoteAccessSettingsPage()
        case .tailscale: TailscaleSettingsPage()
        case .cloudModels: CloudModelsSettingsPage()
        case .privacy: PrivacySettingsPage()
        case .downloads: DownloadsSettingsPage()
        case .diagnostics: DiagnosticsSettingsPage()
        case .systemPrompt: SystemPromptSettingsPage()
        case .learnedProfile: LearnedProfileSettingsPage()
        case .whatsapp: WhatsAppSettingsPage()
        case .execution: ExecutionSettingsPage()
        case .subscriptions: SubscriptionsSettingsPage()
        case .wakePhrase: WakePhraseSettingsPage()
        case .about: AboutSettingsPage()
        case .voice: VoiceSettingsPage()
        }
    }
}

/// The list of pages on the left.
private struct SettingsList: View {
    @Binding var selection: SettingsSection
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 4) {
                Text("Settings").font(.title2.bold()).padding(.horizontal, 12).padding(.bottom, 8)
                ForEach(SettingsSection.groups, id: \.title) { group in
                    Text(group.title.uppercased()).font(.caption2.weight(.semibold)).tracking(0.6).foregroundStyle(.tertiary)
                        .padding(.horizontal, 12).padding(.top, 12).padding(.bottom, 2)
                    ForEach(group.items) { item in SettingsListRow(section: item, selected: selection == item) { selection = item } }
                }
            }
            .padding(.horizontal, 12).padding(.vertical, 8)
        }
        .scrollIndicators(.hidden)
    }
}

private struct SettingsListRow: View {
    let section: SettingsSection
    let selected: Bool
    let action: () -> Void
    @State private var hovering = false
    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                SettingsIconTile(symbol: section.symbol, tint: section.tint, size: 24)
                Text(section.title).lineLimit(1)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 10).padding(.vertical, 6)
            .background(Color.white.opacity(selected ? 0.12 : (hovering ? 0.06 : 0)), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}
