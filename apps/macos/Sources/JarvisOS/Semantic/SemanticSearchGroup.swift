import SwiftUI
import JarvisCore

/// Settings → Memory: search memories and notes by meaning, with a local embedding model.
struct SemanticSearchGroup: View {
    @Environment(AppModel.self) private var model
    @State private var status: SemanticStatus?
    @State private var models: [SemanticModelInfo] = []
    @State private var error: String?

    var body: some View {
        let on = status?.mode == "auto"
        SettingsGroup("Search by meaning", footer: "Finds memories and notes that mean the same thing even when the words differ (“my cat” finds “Miso the kitten”). An embedding model on this Mac turns text into numbers; nothing leaves the Mac. Without one, search uses keywords.") {
            SettingToggleRow(title: "Semantic search", subtitle: "Uses an embedding model already installed on this Mac.",
                             isOn: Binding(get: { on }, set: { v in Task { await set(mode: v ? "auto" : "off") } }))
            if on {
                SettingRow("Embedding model") {
                    DropdownPicker(options: [SettingOption(value: "", title: "Automatic", subtitle: "The best installed embedding model")]
                                   + models.map { SettingOption(value: $0.ref, title: $0.id, subtitle: $0.size.map { ByteText.of($0) }) },
                                   selection: Binding(get: { currentChoice }, set: { v in Task { await set(model: v) } }), minWidth: 200)
                }
                if let s = status {
                    SettingBlock { SettingStatus(text: s.summary, kind: s.state == "on" ? .good : .warning) }
                    if s.state == "no_model", let offer = s.offer {
                        let item = model.downloads.item(offer)
                        SettingRow("Download an embedding model", subtitle: item.map { "\($0.title), about \(ByteText.of($0.size)), \($0.license). Through Ollama on this Mac." }) {
                            Button("Download…") { Task { await model.downloads.offer(offer) { await reload(apply: true) } } }.buttonStyle(GlassButtonStyle())
                        }
                        if let item { SettingBlock { DownloadProgressRow(item: item) } }
                    }
                    if s.state == "on" {
                        SettingRow("Rebuild the index", subtitle: "Embeds every memory and note again (for example after updating the model).") {
                            Button("Rebuild") { Task { await reindex() } }.buttonStyle(GlassButtonStyle())
                        }
                    }
                }
            }
            if let error { SettingBlock { SettingStatus(text: error, kind: .warning) } }
        }
        .task {
            model.downloads.attach(model)
            await model.downloads.refresh()
            await reload(apply: false)
            while !Task.isCancelled {                         // keep the progress line live while it indexes
                try? await Task.sleep(for: .seconds(3))
                if status?.mode == "auto" { await reload(apply: false) }
            }
        }
    }

    private var currentChoice: String { status?.chosen ?? "" }

    private func reload(apply: Bool) async {
        guard let c = model.bridge else { return }
        if apply { _ = try? await c.applySemantic() }
        status = try? await c.semanticStatus()
        if status?.mode == "auto" { models = (try? await c.semanticModels()) ?? [] }
    }
    private func set(mode: String? = nil, model m: String? = nil) async {
        guard let c = model.bridge else { return }
        do { _ = try await c.updateSemanticSettings(mode: mode, model: m); error = nil } catch { self.error = error.localizedDescription }
        await reload(apply: false)
    }
    private func reindex() async {
        guard let c = model.bridge else { return }
        do { status = try await c.reindexSemantic() } catch { self.error = error.localizedDescription }
    }
}
