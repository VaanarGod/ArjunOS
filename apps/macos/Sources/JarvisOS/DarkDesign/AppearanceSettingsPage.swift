import SwiftUI

/// Settings → Appearance. Switches the main window between the Classic and Dark designs, live, and picks the
/// tint of Dark's true black. Stored in UserDefaults under `uiDesign` and `darkTint`; nothing else is read or written.
struct AppearanceSettingsPage: View {
    @Environment(AppModel.self) private var model
    @AppStorage(UIDesign.storageKey) private var design = UIDesign.classic.rawValue
    @AppStorage(DarkTint.storageKey) private var tint = DarkTint.black.rawValue

    private var selection: Binding<UIDesign> {
        Binding(get: { UIDesign(rawValue: design) ?? .classic }, set: { design = $0.rawValue })
    }
    private var current: DarkTint { DarkTint(rawValue: tint) ?? .black }

    var body: some View {
        SettingsPageScaffold(.appearance) {
            SettingsGroup("Window", footer: "Switches right away, no restart needed. In Dark, press ⌘K to jump anywhere and ⌥⌘I to show or hide the inspector.") {
                SettingRow("Design", subtitle: (UIDesign(rawValue: design) ?? .classic).subtitle) {
                    DropdownPicker(options: UIDesign.allCases.map { SettingOption(value: $0, title: $0.title, subtitle: $0.subtitle) },
                                   selection: selection)
                }
                if UIDesign(rawValue: design) == .dark {
                    SettingRow("Black tint", subtitle: "A faint colour in the black and the panels. \(current.title) is on.") {
                        HStack(spacing: 10) {
                            ForEach(DarkTint.allCases) { t in
                                TintSwatch(tint: t, selected: t == current) {
                                    DarkPalette.tint = t          // update the palette first, then the stored value redraws the windows
                                    tint = t.rawValue
                                }
                            }
                        }
                    }
                }
            }
        }
        .onChange(of: design) { _, _ in PhoneSync.appearanceChanged(model) }         // paired iPhones follow the Mac's look
        .onChange(of: tint) { _, _ in PhoneSync.appearanceChanged(model) }
    }
}

/// One tint choice: the tinted black with a lifted panel inside it, ringed when selected.
private struct TintSwatch: View {
    let tint: DarkTint
    let selected: Bool
    let choose: () -> Void

    var body: some View {
        Button(action: choose) {
            ZStack(alignment: .bottomTrailing) {
                RoundedRectangle(cornerRadius: 7).fill(DarkPalette.n(0x000000, tint))
                RoundedRectangle(cornerRadius: 4).fill(DarkPalette.n(0x26272b, tint)).frame(width: 14, height: 10).padding(5)
            }
            .frame(width: 34, height: 26)
            .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(selected ? DarkPalette.accent : DarkPalette.n(0x3a3b40, tint), lineWidth: selected ? 2 : 1))
        }
        .buttonStyle(.plain)
        .help(tint.title)
        .accessibilityLabel(tint.title)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}
