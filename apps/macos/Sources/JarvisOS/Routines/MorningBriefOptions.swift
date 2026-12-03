import SwiftUI
import JarvisCore

/// The morning brief's own settings in the routine editor: what to include, the weather place, and email delivery.
struct MorningBriefOptions: View {
    @Binding var draft: RoutineDraft
    private static let labels = ["calendar": "Calendar", "reminders": "Reminders", "mail": "Unread mail", "weather": "Weather"]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                ForEach(RoutineDraft.morningSections, id: \.self) { s in
                    let on = (draft.sections ?? RoutineDraft.morningSections).contains(s)
                    Button(Self.labels[s] ?? s) { toggle(s, on) }.buttonStyle(GlassButtonStyle(prominent: on))
                }
            }
            if (draft.sections ?? RoutineDraft.morningSections).contains("weather") {
                TextField("Town or city for the weather, e.g. Cary, NC", text: Binding(get: { draft.place ?? "" }, set: { draft.place = $0 }))
                    .textFieldStyle(.roundedBorder)
            }
            if (draft.sections ?? RoutineDraft.morningSections).contains("mail") {
                TextField("Show first (senders or words, comma separated)", text: list(\.mailFocus, RoutineDraft.defaultMailFocus))
                    .textFieldStyle(.roundedBorder)
                TextField("Leave out (senders or words, comma separated)", text: list(\.mailSkip, RoutineDraft.defaultMailSkip))
                    .textFieldStyle(.roundedBorder)
                Text("Newsletters and mass mail are left out unless they match “Show first”.").font(.caption).foregroundStyle(.secondary)
                Toggle("Sum up the important mail with AI", isOn: Binding(get: { draft.aiSummary ?? true }, set: { draft.aiSummary = $0 }))
                    .help("A model on this Mac reads the mail that passed the filters. It is loaded only for the brief and unloaded right after.")
                Toggle("Also include accounts in Apple Mail (school, college)", isOn: Binding(get: { draft.appleMail ?? false }, set: { draft.appleMail = $0 }))
            }
            Toggle("Email it to me", isOn: Binding(get: { draft.deliver?.contains("email") ?? false },
                                                  set: { on in var d = (draft.deliver ?? []).filter { $0 != "email" }; if on { d.append("email") }; draft.deliver = d }))
            Text("Sent from your Mail account (Work → Mail) to its own address, and also shown here. Weather uses the Open-Meteo server in Settings → MCP once its geocoding and weather_forecast tools are trusted. No model is needed.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func list(_ k: WritableKeyPath<RoutineDraft, [String]?>, _ fallback: [String]) -> Binding<String> {
        Binding(get: { (draft[keyPath: k] ?? fallback).joined(separator: ", ") },
                set: { draft[keyPath: k] = $0.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty } })
    }

    private func toggle(_ s: String, _ on: Bool) {
        var cur = draft.sections ?? RoutineDraft.morningSections
        if on { cur.removeAll { $0 == s } } else { cur.append(s) }
        draft.sections = RoutineDraft.morningSections.filter(cur.contains)
    }
}
