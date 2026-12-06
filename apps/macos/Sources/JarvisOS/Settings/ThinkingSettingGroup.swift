import SwiftUI
import JarvisCore

/// Settings → General: whether reasoning models (Qwen 3.5 and others) think before answering.
/// Off by default: on a 4B model on this Mac the same answer took 46 s with thinking and 15 s without.
struct ThinkingSettingGroup: View {
    @Environment(AppModel.self) private var model
    @State private var on = false
    @State private var loaded = false

    var body: some View {
        SettingsGroup("Answers", footer: "Thinking can help with hard questions such as maths or tricky code, but replies take about two to three times longer on a local model.") {
            SettingToggleRow(title: "Think before answering", subtitle: "Lets models that can reason work it out first. Slower.",
                             isOn: Binding(get: { on }, set: { v in on = v; Task { try? await model.bridge?.setChatThinking(v) } }))
                .disabled(!loaded)
        }
        .task(id: model.bridge == nil) {
            guard let c = model.bridge, let v = try? await c.chatThinking() else { return }
            on = v; loaded = true
        }
    }
}
