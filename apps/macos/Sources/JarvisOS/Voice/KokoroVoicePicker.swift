import SwiftUI
import JarvisCore

/// Kokoro's voices: tick the ones you want in your list, pick the one that reads replies, and play a sample of any of them.
/// All 54 voices come in the one Kokoro package, so ticking a voice adds it to your menus straight away (no second download).
struct KokoroVoicePicker: View {
    @Environment(AppModel.self) private var model
    let chosen: String
    let voices: [KokoroVoiceInfo]
    @State private var showAll = false

    var body: some View {
        let v = model.voice
        let picked = voices.filter(\.picked)
        let menu = picked.contains { $0.id == chosen } ? picked : (voices.filter { $0.id == chosen } + picked)
        SettingsGroup("Kokoro voices", footer: "Tick the voices you want in your list; untick the ones you don't. All 54 voices came with the Kokoro download, so nothing more is downloaded. Voices speak best in their own language.") {
            SettingRow("Voice for replies") {
                DropdownPicker(options: menu.map { SettingOption(value: $0.id, title: $0.name, subtitle: "\($0.language) · \($0.gender)") },
                               selection: Binding(get: { chosen }, set: { x in Task { await v.setEngines(tts: switchEngine, kokoroVoice: x) } }),
                               minWidth: 200)
            }
            SettingToggleRow(title: "Show all 54 voices", subtitle: "\(picked.count) in your list", isOn: $showAll)
            SettingBlock {
                LazyVStack(alignment: .leading, spacing: 6) {
                    ForEach(languages(showAll ? voices : picked), id: \.self) { lang in
                        Text(lang).font(.caption.weight(.semibold)).foregroundStyle(.secondary).padding(.top, 6)
                        ForEach((showAll ? voices : picked).filter { $0.language == lang }) { voice in row(voice, picked: picked) }
                    }
                }
            }
        }
    }

    @ViewBuilder private func row(_ voice: KokoroVoiceInfo, picked: [KokoroVoiceInfo]) -> some View {
        let v = model.voice
        HStack(spacing: 10) {
            Toggle("", isOn: Binding(get: { voice.picked }, set: { on in
                var ids = picked.map(\.id)
                if on { ids.append(voice.id) } else { ids.removeAll { $0 == voice.id } }
                if ids.isEmpty { return }                                     // keep at least one voice in the list
                Task { await v.setEngines(kokoroList: ids) }
            })).toggleStyle(.checkbox).labelsHidden().disabled(voice.picked && picked.count == 1)
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 6) {
                    Text(voice.name).font(.callout)
                    if voice.recommended { Image(systemName: "star.fill").font(.caption2).foregroundStyle(.yellow).help("One of Kokoro's best voices") }
                    if voice.id == chosen { Text("In use").font(.caption2.weight(.semibold)).padding(.horizontal, 5).padding(.vertical, 1)
                        .background(Theme.accent.opacity(0.18), in: Capsule()).foregroundStyle(Theme.accent) }
                }
                Text(voice.gender.capitalized).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button { Task { await v.preview(voice.id, text: Self.sample(voice.language, name: model.assistantName)) } } label: {
                Image(systemName: v.previewing == voice.id ? "stop.fill" : "play.fill").frame(width: 16)
            }
            .buttonStyle(GlassButtonStyle()).help("Play a sample")
            if voice.id != chosen {
                Button("Use") { Task { await v.setEngines(tts: switchEngine, kokoroVoice: voice.id, kokoroList: voice.picked ? nil : picked.map(\.id) + [voice.id]) } }
                    .buttonStyle(GlassButtonStyle())
            }
        }
    }

    /// Choosing a Kokoro voice means "speak with Kokoro": switch the engine unless it is already Kokoro or Automatic (which picks Kokoro first).
    private var switchEngine: String? { ["kokoro", "auto"].contains(model.voice.status?.tts.setting ?? "auto") ? nil : "kokoro" }

    private func languages(_ list: [KokoroVoiceInfo]) -> [String] {
        var seen = Set<String>(); return list.map(\.language).filter { seen.insert($0).inserted }
    }

    static func sample(_ language: String, name: String) -> String {
        switch language {
        case "Spanish": "Hola, soy \(name). Así suena mi voz."
        case "French": "Bonjour, je suis \(name). Voici ma voix."
        case "Hindi": "नमस्ते, मैं \(name) हूँ। मेरी आवाज़ ऐसी है।"
        case "Italian": "Ciao, sono \(name). Questa è la mia voce."
        case "Japanese": "こんにちは、\(name)です。これが私の声です。"
        case "Portuguese (Brazil)": "Olá, eu sou \(name). Esta é a minha voz."
        case "Chinese": "你好，我是\(name)。这是我的声音。"
        default: "Hello, I'm \(name). This is how I sound when I read your answers."
        }
    }
}
