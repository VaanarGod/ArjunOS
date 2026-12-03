// SPDX-License-Identifier: Apache-2.0
import SwiftUI

/// Colours shared with the Mac app. Classic: the graphite dark the phone always had. Dark: the Mac's true black
/// (`DarkPalette`), with the black tint chosen on either device (PhoneLook). Read inside views, so they redraw when it changes.
@MainActor
enum PhoneTheme {
    static func hex(_ v: UInt32) -> Color { Color(red: Double((v >> 16) & 0xff) / 255, green: Double((v >> 8) & 0xff) / 255, blue: Double(v & 0xff) / 255) }
    /// A black or grey with a tint mixed in (the Mac's DarkPalette.n).
    static func n(_ v: UInt32, _ tint: String) -> Color {
        let (r, g, b) = PhoneLook.offset(tint)
        func c(_ x: UInt32, _ d: Int) -> Double { Double(min(255, Int(x & 0xff) + d)) / 255 }
        return Color(red: c(v >> 16, r), green: c(v >> 8, g), blue: c(v, b))
    }
    private static var black: Bool { PhoneLook.shared.design == "dark" }
    private static func pick(_ graphite: UInt32, _ trueBlack: UInt32) -> Color { black ? n(trueBlack, PhoneLook.shared.tint) : hex(graphite) }

    static var window: Color { pick(0x16171a, 0x000000) }
    static var surface: Color { pick(0x1f2025, 0x0e0e10) }
    static var raised: Color { pick(0x26272c, 0x1c1d20) }
    static var hairline: Color { pick(0x2a2b30, 0x1c1c1f) }
    static var text: Color { black ? hex(0xececee) : hex(0xe8e8ea) }
    static var muted: Color { black ? hex(0x75777e) : hex(0x7d8088) }
    static var accent: Color { black ? hex(0x4c95ff) : hex(0x3b8cff) }
    static let accentSoft = hex(0x5b9bff)
    static let waiting = hex(0xff7a59)
    static let good = hex(0x3ecf8e)
    static let warn = hex(0xf5b341)
    static let bad = hex(0xff5c5c)
    static var user: Color { pick(0x2a3a55, 0x1a2538) }

    static let spring = Animation.spring(response: 0.42, dampingFraction: 0.82)
}

/// A rounded card on the Dark surface, like the Mac's panels.
struct Card<Content: View>: View {
    var title: String?
    var symbol: String?
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let title {
                Label(title, systemImage: symbol ?? "circle").font(.footnote.weight(.semibold)).foregroundStyle(PhoneTheme.muted)
                    .textCase(.uppercase).labelStyle(.titleAndIcon)
            }
            content
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(PhoneTheme.surface, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).strokeBorder(PhoneTheme.hairline))
    }
}

/// A small status light: green when good, amber when waiting, red when broken, grey when off.
struct StatusDot: View {
    enum Kind { case good, warn, bad, off }
    var kind: Kind
    var pulsing = false
    @State private var on = false
    var color: Color { switch kind { case .good: PhoneTheme.good; case .warn: PhoneTheme.warn; case .bad: PhoneTheme.bad; case .off: PhoneTheme.muted } }
    var body: some View {
        Circle().fill(color).frame(width: 8, height: 8)
            .overlay(Circle().stroke(color.opacity(0.5), lineWidth: 6).scaleEffect(on ? 1.6 : 0.8).opacity(pulsing ? (on ? 0 : 0.8) : 0))
            .onAppear { if pulsing { withAnimation(.easeOut(duration: 1.4).repeatForever(autoreverses: false)) { on = true } } }
            .accessibilityHidden(true)
    }
}

extension PhoneModel.Link {
    var dot: StatusDot.Kind {
        switch self { case .online: .good; case .connecting: .warn; case .offline, .unauthorized: .bad; case .idle: .off }
    }
}
