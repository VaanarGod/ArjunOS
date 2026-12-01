import Foundation

/// macOS 27.3 (26C5047e) crash workaround.
///
/// The system text-cursor indicator (input language / Caps Lock bubble, run by CursorUIViewService) moves its remote
/// view between windows. While doing so AppKit's scroll-edge "pocket" code runs a main-actor check with a broken
/// executor reference and the app crashes with SIGSEGV at 0x7c8. No ArjunOS code is on the stack.
/// Turning the indicator off for ArjunOS only (its own defaults domain) avoids that path. A value the user set
/// themselves (`defaults write com.arjunos.app TSMLanguageIndicatorEnabled -bool true`) is left alone.
enum CursorIndicatorWorkaround {
    static let key = "TSMLanguageIndicatorEnabled"

    static func apply(_ defaults: UserDefaults = .standard) {
        guard defaults.persistentDomain(forName: Bundle.main.bundleIdentifier ?? "")?[key] == nil else { return }
        defaults.set(false, forKey: key)
    }
}
