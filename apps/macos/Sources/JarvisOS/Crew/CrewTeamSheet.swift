// Crew → Team: the sheet that replaced the separate Agents page (round 32, 2026-12-04).
// The content (saved agents, outputs, built for you, search chats, import) is CrewTeamView in Studio/AgentsScreen.swift.
import SwiftUI

struct CrewTeamSheet: View {
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Team").font(.headline)
                    Text("Saved agents join every crew run: the boss hands each piece of work to the agent whose role fits.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            .padding(14)
            CrewTeamView()
        }
        .frame(minWidth: 900, idealWidth: 1080, minHeight: 600, idealHeight: 720)
    }
}
