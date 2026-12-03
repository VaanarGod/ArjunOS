import SwiftUI
import AppKit
import JarvisCore

// The island: a Dynamic-Island-style bar at the top centre of the screen, around the notch. It does everything the pet does:
// click to open or close the mini chat, hover to react, right-click for the same menu, and it shows the same moods
// (thinking, needs approval, answer ready, error) with the same pet (Codex sprite or built-in look). It stays put, so the
// pet's size, position and snap settings do not apply. Nothing here takes keyboard focus or runs a timer while idle.

@MainActor
extension FloatingAssistantController {
    static let islandWing: CGFloat = 44           // room either side of the notch for the pet and the status icon
    static let islandWingExpanded: CGFloat = 92
    static let islandExtra: CGFloat = 30          // the status line below the notch when expanded

    /// The screen with a notch if there is one, otherwise the main screen.
    var islandScreen: NSScreen? {
        NSScreen.screens.first { $0.safeAreaInsets.top > 0 } ?? NSScreen.main ?? NSScreen.screens.first
    }

    func islandFrame(expanded: Bool, on screen: NSScreen) -> CGRect {
        var notch: CGFloat = 0
        if screen.safeAreaInsets.top > 0, let l = screen.auxiliaryTopLeftArea, let r = screen.auxiliaryTopRightArea {
            notch = max(0, screen.frame.width - l.width - r.width)
        }
        if chatJoinedToIsland {                          // as wide as the chat, so the two read as one shape
            let menuBar = screen.safeAreaInsets.top > 0 ? screen.safeAreaInsets.top : min(max(screen.frame.maxY - screen.visibleFrame.maxY, 24), 40)
            let w = max(chatPanelWidth ?? CGFloat(settings.chatWidth), notch + Self.islandWing * 2)
            return CGRect(x: screen.frame.midX - w / 2, y: screen.frame.maxY - max(menuBar, 24), width: w, height: max(menuBar, 24))
        }
        let menuBar = screen.safeAreaInsets.top > 0 ? screen.safeAreaInsets.top : min(max(screen.frame.maxY - screen.visibleFrame.maxY, 24), 40)
        return FloatingLayout.islandFrame(screen: screen.frame, notchWidth: notch, barHeight: menuBar,
                                          wing: expanded ? Self.islandWingExpanded : Self.islandWing, extra: expanded ? Self.islandExtra : 0)
    }

    func syncIsland(animated: Bool = false) {
        guard islandVisible, let screen = islandScreen else { islandPanel?.orderOut(nil); return }
        let panel = islandPanel ?? makeIslandPanel()
        panel.setFrame(islandFrame(expanded: islandExpanded, on: screen), display: true, animate: animated && !reduceMotion)
        panel.orderFrontRegardless()
    }

    private func makeIslandPanel() -> FloatingPetPanel {
        let p = FloatingPetPanel(contentRect: NSRect(x: 0, y: 0, width: 200, height: 32), styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.isOpaque = false; p.backgroundColor = .clear; p.hasShadow = false
        p.level = NSWindow.Level(rawValue: NSWindow.Level.statusBar.rawValue + 1)          // over the menu bar, like the notch itself
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        p.hidesOnDeactivate = false; p.isReleasedWhenClosed = false; p.isMovable = false; p.animationBehavior = .none
        p.title = "\(AppName.current) island"
        if let model = modelForIsland {
            let host = NSHostingView(rootView: IslandView(controller: self).environment(model))
            host.sizingOptions = []
            p.contentView = IslandContainerView(controller: self, hosting: host)
        }
        islandPanel = p
        return p
    }

    func setIslandHovering(_ on: Bool) { islandHovering = on }

    /// The island grows (wider, with a status line) while hovered or while something is happening.
    func setIslandExpanded(_ on: Bool) {
        guard on != islandExpanded else { return }
        islandExpanded = on
        syncIsland(animated: true)
    }

    func makeIslandMenu() -> NSMenu {
        let menu = makePetMenu()
        if let hide = menu.items.first(where: { $0.title == "Hide Pet" }) { hide.title = "Hide Island" }
        return menu
    }

    /// "Look" submenu (Pet / Island / Pet and Island), added to both the pet's and the island's menus.
    func addLookMenu(to menu: NSMenu, at index: Int) {
        let look = NSMenuItem(title: "Look", action: nil, keyEquivalent: ""); let sub = NSMenu()
        for l in CompanionLook.allCases {
            let item = ClosureMenuItem(title: l.title) { [weak self] in self?.setCompanion(l) }
            item.state = l == settings.companion ? .on : .off; sub.addItem(item)
        }
        look.submenu = sub
        menu.insertItem(look, at: min(index, menu.items.count))
    }
}

/// Mouse handling for the island: click toggles the chat, right-click opens the menu, hover expands it. It cannot be dragged.
final class IslandContainerView: NSView {
    private weak var controller: FloatingAssistantController?

    init(controller: FloatingAssistantController, hosting: NSView) {
        self.controller = controller
        super.init(frame: .zero)
        hosting.frame = bounds; hosting.autoresizingMask = [.width, .height]
        addSubview(hosting)
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect], owner: self))
        setAccessibilityElement(true); setAccessibilityRole(.button); setAccessibilityLabel("\(AppName.current) island")
        setAccessibilityHelp("Opens or closes the mini chat")
    }
    required init?(coder: NSCoder) { fatalError() }

    override func hitTest(_ point: NSPoint) -> NSView? { frame.contains(point) ? self : nil }
    override var acceptsFirstResponder: Bool { false }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override var mouseDownCanMoveWindow: Bool { false }
    override func accessibilityPerformPress() -> Bool { Task { @MainActor in controller?.petClicked() }; return true }

    override func mouseEntered(with event: NSEvent) { Task { @MainActor in controller?.setIslandHovering(true) } }
    override func mouseExited(with event: NSEvent) { Task { @MainActor in controller?.setIslandHovering(false) } }
    override func mouseDown(with event: NSEvent) {}
    override func mouseUp(with event: NSEvent) { Task { @MainActor in controller?.petClicked() } }
    override func rightMouseDown(with event: NSEvent) {
        guard let controller else { return }
        MainActor.assumeIsolated { NSMenu.popUpContextMenu(controller.makeIslandMenu(), with: event, for: self) }
    }
}

struct IslandView: View {
    let controller: FloatingAssistantController
    @Environment(AppModel.self) private var model
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var bounce = false
    @State private var celebrating = false

    private var mood: PetMood {
        switch model.menuState {
        case .thinking: .thinking; case .needsApproval: .needsApproval; case .done: .done; case .error: .error; default: .idle
        }
    }
    private var wantsExpanded: Bool { !controller.chatOpen && (controller.islandHovering || mood != .idle) }

    var body: some View {
        let s = controller.settings
        let expanded = controller.islandExpanded
        let active = controller.islandHovering || mood != .idle || controller.chatOpen
        let joined = controller.chatJoinedToIsland
        let radius: CGFloat = joined ? 0 : (expanded ? 20 : 12)
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                avatar(s).frame(width: 26, height: 22).padding(.leading, 12)
                Spacer(minLength: 0)                       // the notch sits here
                status.frame(width: 22, height: 22).padding(.trailing, 12)
            }
            .frame(maxHeight: .infinity)
            if expanded {
                Text(statusLine).font(.system(size: 12, weight: .medium)).foregroundStyle(.white.opacity(0.9))
                    .lineLimit(1).truncationMode(.tail).padding(.horizontal, 14)
                    .frame(height: FloatingAssistantController.islandExtra - 4).frame(maxWidth: .infinity)
                    .transition(.opacity)
            }
        }
        .padding(.bottom, expanded ? 4 : 0)
        .background(UnevenRoundedRectangle(bottomLeadingRadius: radius, bottomTrailingRadius: radius).fill(.black))
        .scaleEffect(bounce ? 1.04 : 1, anchor: .top)
        .opacity(active ? 1 : s.petIdleOpacity)
        .animation(Theme.smooth, value: expanded)
        .animation(Theme.smooth, value: active)
        .onAppear { controller.setIslandExpanded(wantsExpanded) }
        .onChange(of: wantsExpanded) { _, now in controller.setIslandExpanded(now) }
        .onChange(of: controller.petPulse) { _, _ in
            celebrate()
            guard !reduceMotion else { return }
            withAnimation(.spring(response: 0.18, dampingFraction: 0.5)) { bounce = true }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.16) { withAnimation(.spring(response: 0.3, dampingFraction: 0.7)) { bounce = false } }
        }
        .onChange(of: mood) { _, now in if now == .done { celebrate() } }
        .allowsHitTesting(false)                         // the AppKit container handles the mouse
        .accessibilityHidden(true)
    }

    private var statusLine: String {
        switch mood {
        case .thinking: "Thinking…"
        case .needsApproval: "Needs your approval. Click to review."
        case .done: "Answer ready. Click to read it."
        case .error: "Something went wrong. Click for details."
        case .idle: controller.chatOpen ? "Click to close the chat" : "Click to chat  ·  \(controller.settings.hotKey.display)"
        }
    }

    @ViewBuilder private func avatar(_ s: FloatingSettings) -> some View {
        if let sprite = controller.pets.sprite(for: s.petID) {
            PetSpriteView(sprite: sprite, state: spriteState, animate: !reduceMotion, pointHeight: 22)
        } else {
            let color = s.petColor.color
            ZStack {
                Circle().fill(RadialGradient(colors: [color, color.opacity(0.45)], center: UnitPoint(x: 0.35, y: 0.3), startRadius: 0, endRadius: 16))
                face(s.petStyle).foregroundStyle(.white)
            }
            .frame(width: 20, height: 20)
        }
    }

    @ViewBuilder private func face(_ style: PetStyle) -> some View {
        switch style {
        case .orb: Image(systemName: "waveform").font(.system(size: 9, weight: .semibold))
        case .spark: Image(systemName: "sparkles").font(.system(size: 9, weight: .semibold))
        case .monogram: Text(String(model.assistantName.first ?? "A").uppercased()).font(.system(size: 10, weight: .semibold, design: .rounded))
        case .buddy: Image(systemName: mood == .done ? "face.smiling.inverse" : "face.smiling").font(.system(size: 11, weight: .semibold))
        }
    }

    @ViewBuilder private var status: some View {
        switch mood {
        case .thinking:
            Image(systemName: "waveform").font(.system(size: 13, weight: .semibold)).foregroundStyle(controller.settings.petColor.color)
                .symbolEffect(.variableColor.iterative, isActive: !reduceMotion)
        case .needsApproval: icon("hand.raised.fill", .orange)
        case .done: icon("checkmark", .green)
        case .error: icon("exclamationmark", .red)
        case .idle:
            Circle().fill(controller.chatOpen ? Color.green : Color.white.opacity(0.35)).frame(width: 7, height: 7)
        }
    }

    private func icon(_ symbol: String, _ tint: Color) -> some View {
        Image(systemName: symbol).font(.system(size: 10, weight: .bold)).foregroundStyle(.white)
            .frame(width: 18, height: 18).background(Circle().fill(tint))
            .transition(.scale.combined(with: .opacity))
    }

    /// Same choice of Codex animation as the pet (minus dragging, since the island stays put).
    private var spriteState: CodexPetState {
        switch mood {
        case .thinking: return .running
        case .needsApproval: return .waiting
        case .error: return .failed
        default: break
        }
        if celebrating { return .jumping }
        if mood == .done { return .review }
        if controller.islandHovering { return .waving }
        return .idle
    }

    private func celebrate() {
        celebrating = true
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.4) { celebrating = false }
    }
}
