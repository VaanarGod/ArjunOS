// SPDX-License-Identifier: Apache-2.0
import SwiftUI

/// The Mac app's Dark design (apps/macos DarkDesign/DarkDesign.swift `DarkPalette`), so both apps look like one product.
enum PhoneTheme {
    static func hex(_ v: UInt32) -> Color { Color(red: Double((v >> 16) & 0xff) / 255, green: Double((v >> 8) & 0xff) / 255, blue: Double(v & 0xff) / 255) }
    static let window = hex(0x16171a)
    static let surface = hex(0x1f2025)
    static let raised = hex(0x26272c)
    static let hairline = hex(0x2a2b30)
    static let text = hex(0xe8e8ea)
    static let muted = hex(0x7d8088)
    static let accent = hex(0x3b8cff)
    static let accentSoft = hex(0x5b9bff)
    static let waiting = hex(0xff7a59)
    static let good = hex(0x3ecf8e)
    static let warn = hex(0xf5b341)
    static let bad = hex(0xff5c5c)
    static let user = hex(0x2a3a55)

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
