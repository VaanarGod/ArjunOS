import SwiftUI

/// Settings → Appearance. Switches the main window between the Classic and Dark designs, live.
/// Stored in UserDefaults under `uiDesign`; nothing else (chats, memory, settings) is read or written.
struct AppearanceSettingsPage: View {
    @AppStorage(UIDesign.storageKey) private var design = UIDesign.classic.rawValue

    private var selection: Binding<UIDesign> {
        Binding(get: { UIDesign(rawValue: design) ?? .classic }, set: { design = $0.rawValue })
    }

    var body: some View {
        SettingsPageScaffold(.appearance) {
            SettingsGroup("Window", footer: "Switches right away, no restart needed. In Dark, press ⌘K to jump anywhere and ⌥⌘I to show or hide the inspector.") {
                SettingRow("Design", subtitle: (UIDesign(rawValue: design) ?? .classic).subtitle) {
                    DropdownPicker(options: UIDesign.allCases.map { SettingOption(value: $0, title: $0.title, subtitle: $0.subtitle) },
                                   selection: selection)
                }
            }
        }
    }
}
