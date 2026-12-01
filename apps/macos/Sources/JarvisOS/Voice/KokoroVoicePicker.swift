import SwiftUI
import JarvisCore

/// Kokoro's voices: tick the ones you want in your list, pick the one that reads replies, and play a sample of any of them.
/// All 54 voices come in the one Kokoro package, so ticking a voice adds it to your menus straight away (no second download).
struct KokoroVoicePicker: View {
    @Environment(AppModel.self) private var model
    let chosen: String
    let voices: [KokoroVoiceInfo]
    @State private var showAll = false
    @State private var speed: Double?                                       // while the slider is being dragged

    var body: some View {
        let v = model.voice
        let picked = voices.filter(\.picked)
        let listed = picked.contains { $0.id == chosen } ? picked : (voices.filter { $0.id == chosen } + picked)
        let menu = voices.filter { $0.blend != nil && !listed.contains($0) } + listed        // mixed voices (Jarvis) are always offered
        SettingsGroup("Kokoro voices", footer: "Tick the voices you want in your list; untick the ones you don't. All of these came with the Kokoro download, so nothing more is downloaded. Voices speak best in their own language.") {
            SettingRow("Voice for replies") {
                DropdownPicker(options: menu.map { SettingOption(value: $0.id, title: $0.name, subtitle: $0.blend.map { "Mixed: \($0)" } ?? "\($0.language) · \($0.gender)") },
                               selection: Binding(get: { chosen }, set: { x in Task { await v.setEngines(tts: switchEngine, kokoroVoice: x) } }),
                               minWidth: 200)
            }
            if let up = v.status?.tts.engine("kokoro")?.faster, let id = up.first, let it = model.downloads.item(id) {
                SettingRow("Faster voice model", subtitle: "\(ByteText.of(it.size)). \(it.note)") {
                    Button("Download…") { v.offerDownloads(up) }
                        .buttonStyle(GlassButtonStyle()).disabled(it.job != nil || model.downloads.overview?.offline == true)
                }
                if it.job != nil && !it.installed { SettingBlock { DownloadProgressRow(item: it) } }
            } else if v.status?.tts.engine("kokoro")?.fullModel == true {
                SettingStatus(text: "Using the full Kokoro model (faster).", kind: .good)
            }
            SettingRow("Speed", subtitle: String(format: "%.2f×", speed ?? v.status?.tts.speed ?? 1) + ((speed ?? v.status?.tts.speed ?? 1) == 1 ? " (normal)" : "")) {
                HStack(spacing: 8) {
                    Image(systemName: "tortoise").foregroundStyle(.secondary)
                    Slider(value: Binding(get: { speed ?? v.status?.tts.speed ?? 1 }, set: { speed = ($0 * 20).rounded() / 20 }), in: 0.7...1.4,
                           onEditingChanged: { editing in if !editing, let x = speed { Task { await v.setEngines(speed: x); speed = nil } } })
                        .frame(width: 160)
                    Image(systemName: "hare").foregroundStyle(.secondary)
                }
            }
            SettingToggleRow(title: "Show all \(voices.count) voices", subtitle: "\(picked.count) in your list", isOn: $showAll)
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
                Text(voice.blend.map { "Mixed voice: \($0)" } ?? voice.gender.capitalized).font(.caption).foregroundStyle(.secondary)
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
