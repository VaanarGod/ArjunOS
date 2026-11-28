import SwiftUI
import JarvisCore

/// The 26pt strip at the bottom of the Dark design: bridge state, current model, and what is running or waiting.
struct DarkStatusStrip: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        HStack(spacing: 18) {
            BridgeBadge()                                  // the same bridge states and colours as the Classic sidebar
            Text(model.selectedModelShortName ?? "No model")
                .lineLimit(1).truncationMode(.middle)
            Text(activity)
            Spacer(minLength: 0)
            if !model.mcpServers.isEmpty { Text(model.mcpServers.count == 1 ? "1 MCP server" : "\(model.mcpServers.count) MCP servers") }
        }
        .font(.system(size: 11)).foregroundStyle(DarkPalette.muted)
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }

    private var activity: String {
        let running = model.isStreaming ? 1 : 0
        let waiting = model.approvals.count
        return "\(running) running · \(waiting) \(waiting == 1 ? "needs" : "need") you"
    }
}
