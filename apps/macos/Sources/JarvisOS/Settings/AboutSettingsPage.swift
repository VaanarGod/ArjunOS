import SwiftUI
import AppKit
import JarvisCore

/// Settings → About: which version of ArjunOS is running, and the bridge's version next to it.
struct AboutSettingsPage: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        SettingsPageScaffold(.about) {
            SettingsGroup(model.assistantName == AppName.fallback ? "ArjunOS" : "\(model.assistantName) (ArjunOS)") {
                SettingRow("Version") { value("\(AppVersion.running) (build \(AppVersion.runningBuild))") }
                SettingRow("Bridge", subtitle: "The local helper this app starts. It should match the app's version.") {
                    value(model.health?.bridgeVersion ?? "Not running")
                }
                if let h = model.health {
                    SettingRow("Bridge API") { value(h.apiVersion) }
                    if AppVersion.bridgeMismatch(h.bridgeVersion) {
                        SettingBlock {
                            SettingStatus(text: "The bridge is version \(h.bridgeVersion) but the app is \(AppVersion.running). Restart the bridge in Diagnostics, or reinstall ArjunOS.",
                                          kind: .warning)
                        }
                    }
                }
                SettingRow("Copy version info", subtitle: "Handy when reporting a problem.") {
                    Button("Copy") { copyInfo() }.buttonStyle(GlassButtonStyle())
                }
            }
            UpdateGroup()
            UpdateLogGroup()
        }
    }

    private func value(_ s: String) -> some View {
        Text(s).foregroundStyle(.secondary).textSelection(.enabled).monospacedDigit()
    }

    private func copyInfo() {
        let os = ProcessInfo.processInfo.operatingSystemVersionString
        let text = "ArjunOS \(AppVersion.running) (build \(AppVersion.runningBuild)), bridge \(model.health?.bridgeVersion ?? "not running"), macOS \(os)"
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}
