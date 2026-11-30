import Foundation
import JarvisCore

/// The assistant's name (chosen in setup or Settings → General). It replaces "ArjunOS" everywhere in the interface and in the model's
/// system prompt. The app's file name in Applications, its icon, the macOS menu-bar app menu and System Settings entries keep "ArjunOS".
enum AppName {
    static let fallback = "ArjunOS"
    static let maxLength = 40

    /// Single spaces, no line breaks or { } < > (the bridge refuses those), at most 40 characters; empty becomes "ArjunOS".
    static func clean(_ raw: String) -> String {
        let t = raw.filter { !"{}<>".contains($0) }.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return t.isEmpty ? fallback : String(t.prefix(maxLength)).trimmingCharacters(in: .whitespaces)
    }

    /// For code without the AppModel at hand (menu bar, overlays). Reads the saved name.
    static var current: String {
        let s = UserDefaults.standard.string(forKey: "assistantName") ?? ""
        return ["", "JARVIS", "JARVIS OS"].contains(s) ? fallback : clean(s)
    }
}

extension AppModel {
    /// Renames the assistant everywhere: saved at once, shown at once, and sent to the bridge for the system prompt.
    func renameAssistant(_ raw: String) {
        let name = AppName.clean(raw)
        guard name != assistantName else { return }
        assistantName = name
        saveSettings()
        Task { await syncAssistantNameToBridge() }
    }

    func syncAssistantNameToBridge() async {
        guard let c = client else { return }
        struct Only: Codable { var assistantName: String? }
        let _: Only? = try? await c.send("PUT", "/v1/settings", body: Only(assistantName: assistantName))
    }
}
