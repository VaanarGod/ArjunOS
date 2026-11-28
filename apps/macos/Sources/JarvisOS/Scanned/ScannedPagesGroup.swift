import SwiftUI
import JarvisCore

/// Settings → Files → Scanned PDFs: read pages that have no selectable text, on this Mac.
struct ScannedPagesGroup: View {
    @Environment(AppModel.self) private var model
    @State private var status: VisionStatus?
    @State private var error: String?

    var body: some View {
        let on = status?.mode != "off"
        SettingsGroup("Scanned PDFs and pictures", footer: "When the model you chat with can see pictures, scanned pages and images go to it directly. Otherwise their text is recognised on this Mac (Apple text recognition) and passed in, with a small “Read as text” note. Nothing leaves the Mac.") {
            SettingToggleRow(title: "Read scanned pages", isOn: Binding(get: { on }, set: { v in Task { await set(mode: v ? "auto" : "off") } }))
            if on, let s = status {
                SettingRow("Most pages per file", subtitle: "Each page takes a moment to read.") {
                    NumberStepper(value: Binding(get: { s.maxPages }, set: { v in Task { await set(maxPages: v) } }), range: 1...100, step: 5)
                }
            }
            if let error { SettingBlock { SettingStatus(text: error, kind: .warning) } }
        }
        .task { model.downloads.attach(model); await model.downloads.refresh(); await reload() }
    }

    @State private var chosen = ""
    private func chosenOrAuto(_ s: VisionStatus) -> String { s.models.contains(chosen) ? chosen : "" }

    private func reload() async {
        guard let c = model.bridge else { return }
        status = try? await c.visionStatus()
        if let raw = try? await c.ocrModelChoice() { chosen = raw }
    }
    private func set(mode: String? = nil, model m: String? = nil, maxPages: Int? = nil) async {
        guard let c = model.bridge else { return }
        do { _ = try await c.updateOCRSettings(mode: mode, model: m, maxPages: maxPages); error = nil } catch { self.error = error.localizedDescription }
        await reload()
    }
}
