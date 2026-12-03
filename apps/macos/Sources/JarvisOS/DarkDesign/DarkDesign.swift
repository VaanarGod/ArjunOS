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
        case .dark: "True black with a grouped sidebar, an inspector, a ⌘K palette and a status strip."
        }
    }
}

/// The hue mixed into the Dark design's true black. Chosen in Settings → Appearance → Black tint.
/// `.black` is pure neutral black; the others add a faint hue to the black and to every lifted surface.
enum DarkTint: String, CaseIterable, Identifiable {
    case black, midnight, ember, forest, plum
    var id: String { rawValue }
    static let storageKey = "darkTint"
    var title: String {
        switch self {
        case .black: "Pure black"
        case .midnight: "Midnight"
        case .ember: "Ember"
        case .forest: "Forest"
        case .plum: "Plum"
        }
    }
    /// Added to each channel of the neutral blacks and greys (0–255 scale).
    var offset: (r: Int, g: Int, b: Int) {
        switch self {
        case .black: (0, 0, 0)
        case .midnight: (0, 4, 14)
        case .ember: (11, 6, 1)
        case .forest: (0, 9, 5)
        case .plum: (9, 2, 13)
        }
    }
    static var stored: DarkTint { DarkTint(rawValue: UserDefaults.standard.string(forKey: storageKey) ?? "") ?? .black }
}

private struct DarkTintKey: EnvironmentKey { static let defaultValue = DarkTint.black }
extension EnvironmentValues {
    /// The current black tint. Views that draw Dark surfaces read it so they redraw when it changes.
    var darkTint: DarkTint {
        get { self[DarkTintKey.self] }
        set { self[DarkTintKey.self] = newValue }
    }
}

/// Colours of the Dark design: true black, with surfaces lifted a step at a time. Neutral tokens take the chosen tint.
enum DarkPalette {
    /// The tint in use. Loaded once; Settings → Appearance updates it before writing the stored value.
    static var tint: DarkTint = DarkTint.stored

    static func hex(_ v: UInt32) -> Color {
        Color(red: Double((v >> 16) & 0xff) / 255, green: Double((v >> 8) & 0xff) / 255, blue: Double(v & 0xff) / 255)
    }
    private static func channels(_ v: UInt32, _ t: DarkTint) -> (Double, Double, Double) {
        let o = t.offset
        func c(_ x: UInt32, _ d: Int) -> Double { Double(min(255, Int(x & 0xff) + d)) / 255 }
        return (c(v >> 16, o.r), c(v >> 8, o.g), c(v, o.b))
    }
    /// A neutral black or grey with the current tint mixed in.
    static func n(_ v: UInt32, _ t: DarkTint = tint) -> Color {
        let (r, g, b) = channels(v, t)
        return Color(red: r, green: g, blue: b)
    }
    static var window: Color { n(0x000000) }
    static var sidebar: Color { n(0x000000) }
    static var sidebarBorder: Color { n(0x1c1c1f) }
    static var hairline: Color { n(0x1c1c1f) }
    static let text = hex(0xececee)
    static let muted = hex(0x75777e)
    static let item = hex(0xc4c5ca)
    static var itemOn: Color { n(0x17181b) }
    static var field: Color { n(0x111113) }
    static let fieldText = hex(0x85878e)
    static var kbd: Color { n(0x232428) }
    static let kbdText = hex(0xb4b6bc)
    static var border: Color { n(0x26272b) }
    static let pillText = hex(0xa5a7ad)
    static let codeText = hex(0xd6d7db)
    static let youText = hex(0x9a9da4)
    static let answer = hex(0xe6e7ea)
    static var surface: Color { n(0x0b0b0c) }
    static let accent = hex(0x4c95ff)
    static let accentSoft = hex(0x5b9bff)
    static let waiting = hex(0xff7a59)
    static let waitingText = hex(0xffa58a)
    static let ok = hex(0x3ecf6e)
    static var idle: Color { n(0x3e4046) }
    static let approvalBorder = hex(0x3d2219)
    static let approvalFill = hex(0x160e0b)
    static let approvalTitle = hex(0xffc2ae)
    static let approvalCode = hex(0x22180f)
    static let approvalCodeText = hex(0xf1d6cc)
    static var button: Color { n(0x1c1d20) }
    static var nsWindow: NSColor {
        let (r, g, b) = channels(0x000000, tint)
        return NSColor(red: r, green: g, blue: b, alpha: 1)
    }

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
    @Environment(\.darkTint) private var darkTint     // read so surfaces redraw when the tint changes
    func body(content: Content) -> some View {
        if flat {
            let _ = darkTint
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
    func updateNSView(_ nsView: NSView, context: Context) {
        DispatchQueue.main.async { nsView.window?.backgroundColor = DarkPalette.nsWindow }
    }
}
