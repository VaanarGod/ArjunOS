import SwiftUI
import AppKit

/// Which look the main window uses. Chosen in Settings → Appearance. Only the UI changes; no data is touched.
enum UIDesign: String, CaseIterable, Identifiable {
    case classic, dark
    var id: String { rawValue }
    static let storageKey = "uiDesign"
    var title: String { switch self { case .classic: "Classic"; case .dark: "Dark" } }
    var subtitle: String {
        switch self {
        case .classic: "Liquid Glass over a softly moving background. The original look."
        case .dark: "Flat graphite with a grouped sidebar, an inspector, a ⌘K palette and a status strip."
        }
    }
}

/// Colours of the Dark (Desk × Control room) design. Taken from docs/design/ui-directions.html, section "mix".
enum DarkPalette {
    static func hex(_ v: UInt32) -> Color {
        Color(red: Double((v >> 16) & 0xff) / 255, green: Double((v >> 8) & 0xff) / 255, blue: Double(v & 0xff) / 255)
    }
    static let window = hex(0x16171a)
    static let sidebar = hex(0x1c1d21)
    static let sidebarBorder = hex(0x2a2b30)
    static let hairline = hex(0x24252a)
    static let text = hex(0xe8e8ea)
    static let muted = hex(0x7d8088)
    static let item = hex(0xc9cacf)
    static let itemOn = hex(0x2a2c33)
    static let field = hex(0x26272c)
    static let fieldText = hex(0x8d8f96)
    static let kbd = hex(0x33353b)
    static let kbdText = hex(0xb4b6bc)
    static let border = hex(0x33353b)
    static let pillText = hex(0xa5a7ad)
    static let codeText = hex(0xd6d7db)
    static let youText = hex(0x9fa2a9)
    static let answer = hex(0xe2e3e6)
    static let surface = hex(0x1f2025)
    static let accent = hex(0x3b8cff)
    static let accentSoft = hex(0x5b9bff)
    static let waiting = hex(0xff7a59)
    static let waitingText = hex(0xffa58a)
    static let ok = hex(0x3ecf6e)
    static let idle = hex(0x4a4c53)
    static let approvalBorder = hex(0x4a3028)
    static let approvalFill = hex(0x221a17)
    static let approvalTitle = hex(0xffc2ae)
    static let approvalCode = hex(0x2e2320)
    static let approvalCodeText = hex(0xf1d6cc)
    static let button = hex(0x2f3137)
    static let nsWindow = NSColor(red: 0x16 / 255.0, green: 0x17 / 255.0, blue: 0x1a / 255.0, alpha: 1)

    /// The dot colour for an activity status string from the bridge.
    static func dot(forActivity status: String?) -> Color {
        switch status {
        case "running": accentSoft
        case "waiting_approval": waiting
        case "error": Color.red
        case "done": ok
        default: idle
        }
    }
}

/// A small status dot.
struct DarkDot: View {
    let color: Color
    var size: CGFloat = 7
    var body: some View { Circle().fill(color).frame(width: size, height: size) }
}

// MARK: - Flat surfaces instead of glass

private struct FlatDesignKey: EnvironmentKey { static let defaultValue = false }
extension EnvironmentValues {
    /// True inside the Dark design: `liquidGlass` draws a flat graphite surface instead of glass.
    var flatDesign: Bool {
        get { self[FlatDesignKey.self] }
        set { self[FlatDesignKey.self] = newValue }
    }
}

/// Picks Liquid Glass (Classic) or a flat surface (Dark) for `liquidGlass`.
struct DesignAwareGlass<S: InsettableShape>: ViewModifier {
    let shape: S
    let tint: Color?
    let interactive: Bool
    @Environment(\.flatDesign) private var flat
    func body(content: Content) -> some View {
        if flat {
            content
                .background(shape.fill(DarkPalette.surface))
                .background(shape.fill((tint ?? .clear).opacity(tint == nil ? 0 : 0.5)))
                .overlay(shape.strokeBorder(DarkPalette.border, lineWidth: 1).allowsHitTesting(false))
        } else {
            content.classicLiquidGlass(in: shape, tint: tint, interactive: interactive)
        }
    }
}

/// Makes the window background graphite while the Dark design is showing (WindowAccessor sets the Classic colour).
struct DarkWindowTint: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        let v = NSView()
        DispatchQueue.main.async { v.window?.backgroundColor = DarkPalette.nsWindow }
        return v
    }
    func updateNSView(_ nsView: NSView, context: Context) {}
}
