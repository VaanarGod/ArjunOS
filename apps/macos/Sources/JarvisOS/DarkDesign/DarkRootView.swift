import SwiftUI
import JarvisCore

/// Window-level UI state of the Dark design only (never saved with conversations or settings).
@MainActor @Observable
final class DarkUIState {
    var paletteOpen = false
    var inspectorShown = false          // open AND the window is wide enough (set by DarkRootView)
    var inspectorOpen: Bool = UserDefaults.standard.object(forKey: "darkInspectorOpen") as? Bool ?? true {
        didSet { UserDefaults.standard.set(inspectorOpen, forKey: "darkInspectorOpen") }
    }
}

/// The Dark design ("Desk × Control room"): flat graphite, grouped sidebar, document chat, inspector, ⌘K and a status strip.
struct DarkRootView: View {
    @Environment(AppModel.self) private var model
    @State private var ui = DarkUIState()

    static let sidebarWidth: CGFloat = 232
    static let inspectorWidth: CGFloat = 236
    private let minMain: CGFloat = 480
    private let minBrowser: CGFloat = 360

    private func browserWidth(_ avail: CGFloat) -> CGFloat {
        let maxW = max(minBrowser, avail - minMain)
        return min(maxW, max(minBrowser, (avail + Self.sidebarWidth) * CGFloat(model.browser.paneFraction)))
    }

    var body: some View {
        let browser = model.visibleBrowser
        HStack(spacing: 0) {
            DarkSidebar()
                .frame(width: Self.sidebarWidth)
                .background(DarkPalette.sidebar)
                .overlay(alignment: .trailing) { Rectangle().fill(DarkPalette.sidebarBorder).frame(width: 1) }
            VStack(spacing: 0) {
                GeometryReader { geo in
                    let showInspector = ui.inspectorOpen && model.selection == .chat
                        && geo.size.width - (browser.isOpen || model.doc.isOpen ? browserWidth(geo.size.width) : 0) >= minMain + Self.inspectorWidth
                    HStack(spacing: 0) {
                        VStack(spacing: 0) {
                            if case .failed(let msg) = model.bridgeState { BridgeFailureBanner(message: msg).padding(.top, 12) }
                            if let e = model.lastError { ErrorStrip(text: e) }
                            detail.id(model.selection)
                        }
                        .frame(minWidth: minMain, maxWidth: .infinity)
                        .overlay(alignment: .topTrailing) {               // the chat has the toggle in its title bar; other screens get it here
                            if model.selection != .chat && !browser.isOpen {
                                HStack(spacing: 6) { DarkDocButton(); DarkBrowserButton() }.padding(.top, 10).padding(.trailing, 16).transition(.opacity)
                            }
                        }
                        if browser.isOpen {
                            SplitHandle(totalWidth: geo.size.width + Self.sidebarWidth)
                            BrowserPane()
                                .frame(width: browserWidth(geo.size.width))
                                .padding(.trailing, 8).padding(.vertical, 8)
                                .transition(.move(edge: .trailing).combined(with: .opacity))
                        } else if model.doc.isOpen {
                            SplitHandle(totalWidth: geo.size.width + Self.sidebarWidth)
                            DocPane()
                                .frame(width: browserWidth(geo.size.width))
                                .padding(.trailing, 8).padding(.vertical, 8)
                                .transition(.move(edge: .trailing).combined(with: .opacity))
                        }
                        if showInspector {
                            DarkInspector()
                                .frame(width: Self.inspectorWidth)
                                .overlay(alignment: .leading) { Rectangle().fill(DarkPalette.hairline).frame(width: 1) }
                                .transition(.move(edge: .trailing).combined(with: .opacity))
                        }
                    }
                    .frame(width: geo.size.width, height: geo.size.height)
                    .animation(Theme.gentle, value: browser.isOpen)
                    .animation(Theme.gentle, value: model.doc.isOpen)
                    .animation(Theme.smooth, value: showInspector)
                    .onChange(of: showInspector, initial: true) { _, v in ui.inspectorShown = v }
                }
                DarkStatusStrip()
                    .frame(height: 26)
                    .overlay(alignment: .top) { Rectangle().fill(DarkPalette.hairline).frame(height: 1) }
            }
        }
        .background(DarkPalette.window.ignoresSafeArea())
        .foregroundStyle(DarkPalette.text)
        .tint(DarkPalette.accent)
        .environment(\.flatDesign, true)
        .environment(ui)
        .overlay { if ui.paletteOpen { CommandPalette().environment(ui).transition(.opacity) } }
        .animation(.easeOut(duration: 0.15), value: ui.paletteOpen)
        .background { shortcuts }
        .overlay { if model.needsWelcome && !model.showSetupWizard { WelcomeOverlay().transition(.opacity) } }
        .overlay { if model.showSetupWizard { SetupWizardOverlay().transition(.opacity) } }
        .sheet(item: Binding(get: { model.downloads.consentItem }, set: { if $0 == nil { model.downloads.decline() } })) { item in
            DownloadConsentSheet(item: item)
        }
        .animation(.smooth(duration: 0.25), value: model.needsWelcome)
        .frame(minWidth: browser.isOpen ? 1180 : 1020, minHeight: 680)
        .environment(browser)
        .environment(\.openURL, OpenURLAction { url in model.openLink(url); return .handled })
        .background(WindowAccessor())
        .background(DarkWindowTint())
        .preferredColorScheme(.dark)
    }

    /// Invisible buttons that carry the Dark design's keyboard shortcuts.
    private var shortcuts: some View {
        ZStack {
            Button("Go to or ask") { ui.paletteOpen.toggle() }.keyboardShortcut("k", modifiers: .command)
            Button("Toggle Inspector") { ui.inspectorOpen.toggle() }.keyboardShortcut("i", modifiers: [.command, .option])
        }
        .opacity(0).frame(width: 0, height: 0).allowsHitTesting(false).accessibilityHidden(true)
    }

    @ViewBuilder private var detail: some View {
        if model.selection == .chat { DarkChatScreen() } else { DarkScreen { SectionContent(section: model.selection) } }
    }
}

/// Secondary screens in the Dark design: same content as Classic, on the flat background.
struct DarkScreen<Content: View>: View {
    private let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }
    var body: some View { content.padding(.top, 30).frame(maxWidth: .infinity, maxHeight: .infinity) }
}
