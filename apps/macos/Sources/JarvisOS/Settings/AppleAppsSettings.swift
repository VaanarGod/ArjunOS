import SwiftUI
import AppKit
import JarvisCore

/// Settings → Files: one switch for Calendar and Apple Notes in chat (bridge setting `apple_apps_enabled`).
struct AppleAppsSettingsGroup: View {
    @Environment(AppModel.self) private var model
    @State private var on: Bool? = nil
    @State private var error: String? = nil

    private struct Only: Codable { var appleAppsEnabled: Bool? }

    var body: some View {
        SettingsGroup("Calendar and Apple Notes",
                      footer: "Ask in chat, for example “add dentist Friday at 3pm to my calendar”, “create a note called Groceries with milk and eggs”, “add oat milk to my groceries note” or “what’s on my calendar tomorrow?”. Nothing is ever deleted or overwritten. The first time, macOS asks whether ArjunOS may control Calendar and Notes.") {
            SettingToggleRow(title: "Let the assistant use Calendar and Notes",
                             subtitle: "Adds events, creates and adds to notes, and reads them to answer you. Works with small local models.",
                             isOn: Binding(get: { on ?? true }, set: { v in on = v; Task { await save(v) } }))
                .disabled(on == nil)
            SettingRow("Permission", subtitle: "If macOS said no earlier, allow ArjunOS under Automation.") {
                Button("Open Automation settings") {
                    if let u = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation") { NSWorkspace.shared.open(u) }
                }.buttonStyle(GlassButtonStyle())
            }
            if let e = error { SettingStatus(text: e, kind: .bad) }
        }
        .task { await load() }
    }

    private func load() async {
        guard let c = model.bridge else { return }
        do { on = (try await c.get("/v1/settings", as: Only.self)).appleAppsEnabled ?? true; error = nil }
        catch { self.error = error.localizedDescription }
    }

    private func save(_ v: Bool) async {
        guard let c = model.bridge else { return }
        do { let r: Only = try await c.send("PUT", "/v1/settings", body: Only(appleAppsEnabled: v)); on = r.appleAppsEnabled ?? v; error = nil }
        catch { self.error = error.localizedDescription; await load() }
    }
}
