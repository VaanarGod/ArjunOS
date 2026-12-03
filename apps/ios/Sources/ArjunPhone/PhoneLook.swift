// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import JarvisCore

/// The phone's look, shared with the Mac (Settings → Appearance there): Classic = the graphite dark the phone always had;
/// Dark = the Mac's true black with its black tint. Following the Mac is on by default; the newest change on either side wins.
@MainActor @Observable
final class PhoneLook {
    static let shared = PhoneLook()
    static let designs = ["classic", "dark"]
    static let tints = ["black", "midnight", "ember", "forest", "plum"]

    private(set) var design: String
    private(set) var tint: String
    private(set) var updated: Double
    var followMac: Bool { didSet { UserDefaults.standard.set(followMac, forKey: "look.followMac"); if followMac { onChange?() } } }
    /// Set by PhoneModel: sends a change made here to the Mac.
    @ObservationIgnored var onChange: (() -> Void)?

    private init() {
        let d = UserDefaults.standard
        design = d.string(forKey: "look.design") ?? "classic"
        tint = d.string(forKey: "look.tint") ?? "black"
        updated = d.double(forKey: "look.updated")
        followMac = d.object(forKey: "look.followMac") as? Bool ?? true
    }

    var shared: SharedAppearance { SharedAppearance(design: design, tint: tint, updated: updated) }

    /// Chosen on this phone.
    func choose(design: String? = nil, tint: String? = nil) {
        store(design ?? self.design, tint ?? self.tint, Date().timeIntervalSince1970)
        onChange?()
    }

    /// Came from the Mac.
    func apply(_ a: SharedAppearance) {
        guard Self.designs.contains(a.design), Self.tints.contains(a.tint) else { return }
        withAnimation(.easeInOut(duration: 0.25)) { store(a.design, a.tint, a.updated) }
    }

    private func store(_ d: String, _ t: String, _ u: Double) {
        design = d; tint = t; updated = u
        let s = UserDefaults.standard
        s.set(d, forKey: "look.design"); s.set(t, forKey: "look.tint"); s.set(u, forKey: "look.updated")
    }

    static func tintTitle(_ t: String) -> String {
        switch t { case "midnight": "Midnight"; case "ember": "Ember"; case "forest": "Forest"; case "plum": "Plum"; default: "Pure black" }
    }
    /// Added to each channel of the blacks and greys (the Mac's DarkTint offsets, 0–255).
    static func offset(_ t: String) -> (Int, Int, Int) {
        switch t { case "midnight": (0, 4, 14); case "ember": (11, 6, 1); case "forest": (0, 9, 5); case "plum": (9, 2, 13); default: (0, 0, 0) }
    }
}

/// Settings → Appearance on the phone.
struct AppearanceSettingsView: View {
    @Environment(PhoneModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    private var look: PhoneLook { PhoneLook.shared }
    var body: some View {
        @Bindable var look = look
        NavigationStack {
            Form {
                Section {
                    Picker("Design", selection: Binding(get: { look.design }, set: { look.choose(design: $0) })) {
                        Text("Classic").tag("classic")
                        Text("Dark").tag("dark")
                    }
                    .pickerStyle(.segmented)
                } footer: { Text(look.design == "dark" ? "True black, like the Mac's Dark design." : "Soft graphite, like the Mac's Classic design.") }
                if look.design == "dark" {
                    Section("Black tint") {
                        HStack(spacing: 12) {
                            ForEach(PhoneLook.tints, id: \.self) { t in
                                Button { look.choose(tint: t) } label: { TintSwatch(tint: t, selected: t == look.tint) }
                                    .buttonStyle(.plain).accessibilityLabel(PhoneLook.tintTitle(t))
                                    .accessibilityAddTraits(t == look.tint ? .isSelected : [])
                            }
                        }
                        .frame(maxWidth: .infinity)
                        Text(PhoneLook.tintTitle(look.tint)).font(.footnote).foregroundStyle(PhoneTheme.muted)
                    }
                }
                Section {
                    Toggle("Same look as my Mac", isOn: $look.followMac)
                } footer: { Text("Changes here show up on the Mac, and changes on the Mac show up here, whichever was made last.") }
            }
            .scrollContentBackground(.hidden).background(PhoneTheme.window.ignoresSafeArea())
            .navigationTitle("Appearance").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
        }
    }
}

private struct TintSwatch: View {
    let tint: String
    let selected: Bool
    var body: some View {
        ZStack(alignment: .bottomTrailing) {
            RoundedRectangle(cornerRadius: 10).fill(PhoneTheme.n(0x000000, tint))
            RoundedRectangle(cornerRadius: 5).fill(PhoneTheme.n(0x26272b, tint)).frame(width: 18, height: 13).padding(6)
        }
        .frame(width: 46, height: 36)
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(selected ? PhoneTheme.accent : PhoneTheme.n(0x3a3b40, tint), lineWidth: selected ? 2 : 1))
    }
}
