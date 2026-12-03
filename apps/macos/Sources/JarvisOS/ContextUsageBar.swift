import SwiftUI
import JarvisCore

/// In the composer: how much of the model's context window this chat uses, with "Compact" to fold earlier turns into a summary.
struct ContextUsageBar: View {
    @Environment(AppModel.self) private var model
    @State private var window: Int?
    @State private var showing = false

    var body: some View {
        let report = model.contextReports[model.current.id]
        let (used, estimated) = ContextUsage.used(messages: model.current.messages, report: report)
        let win = report?.window ?? window
        let frac = ContextUsage.fraction(used: used, window: win)
        Button { showing.toggle() } label: {
            HStack(spacing: 6) {
                if model.isCompacting { ProgressView().controlSize(.mini) }
                if let frac {
                    Capsule().fill(.quaternary).frame(width: 46, height: 5)
                        .overlay(alignment: .leading) { Capsule().fill(tint(frac)).frame(width: max(3, 46 * frac), height: 5) }
                    Text("\(Int((frac * 100).rounded()))%").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                } else {
                    Text(short(used) + " tokens").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Context used by this chat. Click to compact it.")
        .popover(isPresented: $showing, arrowEdge: .top) { details(used: used, estimated: estimated, window: win, frac: frac) }
        .task(id: model.selectedModelKey) { await loadWindow() }
    }

    private func details(used: Int, estimated: Bool, window: Int?, frac: Double?) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Context window").font(.headline)
            if let frac, let window {
                ProgressView(value: frac).tint(tint(frac))
                Text("\(estimated ? "About " : "")\(used.formatted()) of \(window.formatted()) tokens used (\(Int((frac * 100).rounded()))%)")
                    .font(.callout.monospacedDigit())
            } else {
                Text("\(estimated ? "About " : "")\(used.formatted()) tokens used. This model's server doesn't report its window.").font(.callout)
            }
            Text(frac.map { $0 >= 0.8 } == true
                 ? "Nearly full: the oldest messages will soon be left out of answers. Compacting keeps their gist."
                 : "When the window fills up, the oldest messages are left out of answers.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Divider()
            HStack {
                Button {
                    showing = false; model.compactConversation()
                } label: { Label(model.isCompacting ? "Compacting…" : "Compact conversation", systemImage: "arrow.down.right.and.arrow.up.left") }
                    .disabled(model.isStreaming || model.isCompacting || ContextUsage.split(model.current.messages) == nil)
                Spacer()
            }
            Text("The model summarises the earlier messages; your latest question and its answer stay as they are.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(14).frame(width: 300)
    }

    private func tint(_ f: Double) -> Color { f >= 0.9 ? .red : f >= 0.7 ? .orange : .accentColor }
    private func short(_ n: Int) -> String { n >= 1000 ? String(format: "%.1fK", Double(n) / 1000) : "\(n)" }

    private func loadWindow() async {
        guard let c = model.bridge, let parts = ChatEditing.splitModelKey(model.selectedModelKey) else { window = nil; return }
        window = (try? await c.contextInfo(endpoint: parts.endpoint, model: parts.model))?.window
    }
}
