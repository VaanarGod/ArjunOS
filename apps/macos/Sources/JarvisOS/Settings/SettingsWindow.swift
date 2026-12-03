import SwiftUI
import AppKit
import JarvisCore

/// The Settings window: a normal, movable window with the standard close button. Opening it never changes
/// what the main window shows, so a temporary chat or a running crew stays exactly where it was.
/// Opened by `AppModel.openSettings(_:)` (sidebar Settings row, profile button, ⌘, and deep links from other screens).
struct SettingsWindowRoot: View {
    @Environment(AppModel.self) private var model
    @AppStorage(UIDesign.storageKey) private var design = UIDesign.classic.rawValue
    @AppStorage(DarkTint.storageKey) private var tint = DarkTint.black.rawValue           // Settings → Appearance → Black tint

    var body: some View {
        let dark = UIDesign(rawValue: design) == .dark
        SettingsView()
            .padding(.top, 6)
            .frame(minWidth: 820, minHeight: 560)
            .background { if dark { DarkPalette.window.ignoresSafeArea() } else { AmbientBackground(paused: true).ignoresSafeArea() } }
            .foregroundStyle(dark ? DarkPalette.text : Color.primary)
            .tint(dark ? DarkPalette.accent : Theme.accent)
            .environment(\.flatDesign, dark)
            .environment(\.darkTint, DarkTint(rawValue: tint) ?? .black)
            .environment(model.visibleBrowser)
            .preferredColorScheme(.dark)
            .background(AuxiliaryWindowMarker())
    }
}

/// Registers the hosting window as "not the main window", so the sleep icon, ⇧⌘B widening and "Open ArjunOS" ignore it.
struct AuxiliaryWindowMarker: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        let v = NSView()
        DispatchQueue.main.async {
            guard let w = v.window else { return }
            AppWindows.auxiliary.add(w)
            w.appearance = NSAppearance(named: .darkAqua)
            w.tabbingMode = .disallowed
        }
        return v
    }
    func updateNSView(_ nsView: NSView, context: Context) {}
}

/// "Settings…" (⌘,) in the app menu.
struct OpenSettingsCommand: View {
    let model: AppModel
    var body: some View {
        Button("Settings…") { model.openSettings() }.keyboardShortcut(",", modifiers: .command)
    }
}
