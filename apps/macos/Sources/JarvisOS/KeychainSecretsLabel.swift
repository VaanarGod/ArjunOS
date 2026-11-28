import SwiftUI
import JarvisCore

/// Under an MCP server: how many of its credentials live in the macOS Keychain instead of its JSON file.
struct KeychainSecretsLabel: View {
    @Environment(AppModel.self) private var model
    let server: String
    var refresh: String = ""                 // changes when the server's file changes, so the count is read again
    @State private var count = 0
    var body: some View {
        Group {
            if count > 0 {
                Label("\(count) secret\(count == 1 ? "" : "s") kept in the macOS Keychain; the file holds only a reference", systemImage: "key.fill")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .task(id: server + refresh) { count = ((try? await model.bridge?.mcpKeychainCounts()) ?? [:])[server] ?? 0 }
    }
}
