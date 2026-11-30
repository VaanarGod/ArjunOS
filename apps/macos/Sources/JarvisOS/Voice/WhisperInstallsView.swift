import SwiftUI
import AppKit
import JarvisCore

/// Settings → Voice → "Whisper on this Mac": every Whisper program, model, Python package and app the bridge found (read-only scan).
/// Scans only when opened or when Scan again is pressed (no timer). Each row can be shown in Finder; nothing is changed or deleted.
struct WhisperInstallsGroup: View {
    @Environment(AppModel.self) private var model
    @State private var result: WhisperInstalls?
    @State private var scanning = false
    @State private var error: String?

    var body: some View {
        SettingsGroup("Whisper on this Mac", footer: footer) {
            if let result {
                if result.items.isEmpty {
                    SettingBlock { Text("No Whisper programs, models or apps found.").font(.callout).foregroundStyle(.secondary) }
                }
                ForEach(result.groups, id: \.0) { title, items in
                    SettingBlock {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("\(title)s (\(items.count))").font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                            ForEach(items) { row($0) }
                        }
                    }
                }
            } else if let error {
                SettingStatus(text: error, kind: .bad)
            }
            SettingRow("Scan", subtitle: scanning ? "Looking…" : result.map { "\($0.items.count) found · \(SetupSupport.gb(Int64($0.totalBytes))) of programs, models and apps" }) {
                Button(scanning ? "Scanning…" : (result == nil ? "Scan" : "Scan again")) { Task { await scan() } }
                    .buttonStyle(GlassButtonStyle()).disabled(scanning)
            }
        }
        .task { if result == nil { await scan() } }
    }

    private var footer: String {
        "Looks in Homebrew, your PATH, whisper.cpp folders, model caches (whisper.cpp, OpenAI, Hugging Face), Python packages, Applications and \(model.assistantName)'s own downloads. It only looks: nothing is run, changed or deleted. “In use” marks what push-to-talk uses now."
    }

    private func row(_ i: WhisperInstalls.Item) -> some View {
        HStack(spacing: 8) {
            Image(systemName: symbol(i.kind)).foregroundStyle(.secondary).frame(width: 16)
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 6) {
                    Text(i.name).font(.callout.weight(.medium))
                    if i.inUse { Text("In use").font(.caption2.weight(.semibold)).padding(.horizontal, 6).padding(.vertical, 1).background(Color.green.opacity(0.2), in: Capsule()).foregroundStyle(.green) }
                }
                Text("\(i.source) · \((i.path as NSString).abbreviatingWithTildeInPath)").font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
            }
            Spacer()
            if i.size > 0 { Text(SetupSupport.gb(Int64(i.size))).font(.caption).monospacedDigit().foregroundStyle(.secondary) }
            Button { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: i.path)]) } label: { Image(systemName: "folder") }
                .buttonStyle(.plain).foregroundStyle(.secondary).help("Show in Finder")
        }
    }

    private func symbol(_ kind: String) -> String {
        switch kind { case "program": "terminal"; case "model": "cube.box"; case "python": "chevron.left.forwardslash.chevron.right"; case "app": "app"; default: "folder" }
    }

    private func scan() async {
        guard let c = model.client else { error = "The bridge is not running."; return }
        scanning = true; defer { scanning = false }
        do { result = try await c.whisperInstalls(); error = nil } catch { self.error = error.localizedDescription }
    }
}
