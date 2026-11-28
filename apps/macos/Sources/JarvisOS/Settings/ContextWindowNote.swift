import SwiftUI
import JarvisCore

/// Under every "how much text" setting: the selected model's real context window and how much fits in it.
struct ContextWindowNote: View {
    @Environment(AppModel.self) private var model
    var showLimit = false
    @State private var info: ContextInfo?
    @State private var cap = 8192

    var body: some View {
        Group {
            if showLimit {
                SettingRow("Context window to ask for", subtitle: "Never more than the model supports. Bigger windows read more but use more memory.") {
                    DropdownPicker(options: [4096, 8192, 16384, 32768, 65536, 131072].map { SettingOption(value: $0, title: "\($0 / 1024)K tokens") }
                                   + ([4096, 8192, 16384, 32768, 65536, 131072].contains(cap) ? [] : [SettingOption(value: cap, title: "\(cap.formatted()) tokens")]),
                                   selection: Binding(get: { cap }, set: { v in Task { await setCap(v) } }))
                }
            }
            if let info, let name = model.selectedModelShortName {
                SettingBlock { SettingStatus(text: info.summary(modelName: name), kind: .info) }
            }
        }
        .task(id: model.selectedModelKey) { await load() }
    }

    private func load() async {
        guard let c = model.bridge, let parts = ChatEditing.splitModelKey(model.selectedModelKey) else { info = nil; return }
        cap = (try? await c.contextMaxTokens()) ?? cap
        info = try? await c.contextInfo(endpoint: parts.endpoint, model: parts.model)
    }
    private func setCap(_ v: Int) async {
        guard let c = model.bridge else { return }
        try? await c.setContextMaxTokens(v); await load()
    }
}
