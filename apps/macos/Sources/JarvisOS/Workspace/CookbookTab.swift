// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus's Cookbook "what fits my machine" list (static/js/cookbook + routes/hwfit_routes.py). See NOTICE.
import SwiftUI
import JarvisCore

@MainActor @Observable
final class CookbookScreenModel {
    var useCase: String? = nil
    var fitOnly = true
    var result: CookbookResult?
    var loading = false
    var preparing: String?
    var error: String?

    func load(_ app: AppModel, fresh: Bool = false) async {
        guard let c = app.bridge else { return }
        loading = true; defer { loading = false }
        do { result = try await c.cookbook(useCase: useCase, limit: 40, fitOnly: fitOnly, fresh: fresh); error = nil }
        catch { self.error = error.localizedDescription }
    }

    func download(_ app: AppModel, _ m: JarvisCore.CookbookModel) async {
        guard let c = app.bridge else { return }
        preparing = m.name; defer { preparing = nil }
        do {
            let id = try await c.prepareCookbookDownload(m.name)
            await app.downloads.offer(id, then: { [weak self] in
                await app.rescan()
                await self?.load(app)
            })
        } catch { self.error = error.localizedDescription }
    }

}

struct CookbookTab: View {
    @Environment(AppModel.self) private var model
    @State private var cb = CookbookScreenModel()
    private let useCases: [(String?, String)] = [(nil, "Everything"), ("chat", "Chat"), ("coding", "Coding"), ("reasoning", "Reasoning"), ("multimodal", "Images in")]

    var body: some View {
        @Bindable var c = cb
        VStack(alignment: .leading, spacing: 12) {
            if let s = cb.result?.system { systemCard(s) }
            HStack(spacing: 10) {
                Picker("Use", selection: $c.useCase) { ForEach(useCases, id: \.1) { u in Text(u.1).tag(u.0) } }
                    .pickerStyle(.segmented).frame(maxWidth: 460)
                Toggle("Only models that fit", isOn: $c.fitOnly).toggleStyle(.switch)
                Spacer()
                if cb.loading { ProgressView().controlSize(.small) }
                Button("Rescan this Mac") { Task { await cb.load(model, fresh: true) } }.buttonStyle(GlassButtonStyle())
            }
            if let e = cb.error { SettingStatus(text: e, kind: .bad) }
            if cb.result?.ollama == false { SettingStatus(text: "Ollama isn't running, so models can't be downloaded yet. Start Ollama and rescan.", kind: .warning) }
            if cb.result?.offline == true { SettingStatus(text: "Offline mode is on, so downloads are blocked.", kind: .warning) }
            ScrollView {
                LazyVStack(spacing: 8) {
                    ForEach(cb.result?.models ?? []) { m in row(m) }
                    if cb.result?.models.isEmpty == true { Text("Nothing in the cookbook fits this Mac with these filters.").foregroundStyle(.secondary) }
                }
            }
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .task(id: "\(cb.useCase ?? "all")-\(cb.fitOnly)") { await cb.load(model) }
    }

    private func systemCard(_ s: CookbookSystem) -> some View {
        WorkspaceCard {
            HStack(spacing: 18) {
                Label(s.gpuName ?? s.cpuName ?? "This Mac", systemImage: "cpu").font(.headline)
                if let t = s.totalRamGb { Text("\(t, specifier: "%.0f") GB memory").foregroundStyle(.secondary) }
                if let v = s.gpuVramGb { Text("\(v, specifier: "%.0f") GB usable by the GPU").foregroundStyle(.secondary) }
                if let a = s.availableRamGb { Text("\(a, specifier: "%.0f") GB free now").foregroundStyle(.secondary) }
                Spacer()
                Text("Ranked by Odysseus's hardware-fit score").font(.caption).foregroundStyle(.tertiary)
            }
        }
    }

    private func fitColor(_ f: String) -> Color { switch f { case "perfect": .green; case "good": .teal; case "marginal": .orange; default: .red } }

    private func row(_ m: JarvisCore.CookbookModel) -> some View {
        WorkspaceCard {
            HStack(alignment: .top, spacing: 14) {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 8) {
                        Text(m.name).font(.headline.monospaced())
                        Text(m.fitLevel.replacingOccurrences(of: "_", with: " ").capitalized)
                            .font(.caption.bold()).padding(.horizontal, 6).padding(.vertical, 2)
                            .background(fitColor(m.fitLevel).opacity(0.2), in: Capsule()).foregroundStyle(fitColor(m.fitLevel))
                        Text(m.useCase.capitalized).font(.caption).foregroundStyle(.secondary)
                    }
                    Text(m.description).font(.callout).foregroundStyle(.secondary).lineLimit(2)
                    HStack(spacing: 12) {
                        Text("\(m.requiredGb, specifier: "%.1f") GB")
                        Text("~\(m.speedTps, specifier: "%.0f") tokens/s")
                        Text("\(m.context / 1024)K context")
                        Text(m.quant)
                        Text(m.license)
                    }.font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 6) {
                    Text("\(m.score, specifier: "%.0f")").font(.title3.bold().monospacedDigit())
                    if m.installed { Label("Installed", systemImage: "checkmark.circle.fill").foregroundStyle(.green).font(.callout) }
                    else if let job = model.downloads.item(m.downloadId)?.job, job.active {
                        ProgressView().controlSize(.small)
                    } else {
                        Button { Task { await cb.download(model, m) } } label: { Label("Download", systemImage: "arrow.down.circle") }
                            .buttonStyle(GlassButtonStyle(prominent: true))
                            .disabled(cb.preparing != nil || cb.result?.ollama == false || cb.result?.offline == true)
                    }
                }
            }
        }
    }
}
