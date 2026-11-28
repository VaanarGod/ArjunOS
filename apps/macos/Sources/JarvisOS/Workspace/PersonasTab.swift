// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus presets / character templates (static/js/presets.js, src/preset_manager.py). See NOTICE.
import SwiftUI
import JarvisCore

struct PersonasTab: View {
    @Environment(AppModel.self) private var model
    @State private var list: PersonaList?
    @State private var editing: PersonaRecord?
    @State private var creating = false
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("A persona changes how your assistant talks: its name, its instructions and how creative it is. The one you switch on is used in every new chat; any persona can also join a group chat.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if let l = list {
                    SettingsGroup("In chat") {
                        SettingRow("Active persona", subtitle: "Persona continuity notes are kept separately for each persona and update after your chats.") {
                            Picker("", selection: Binding(get: { l.active }, set: { v in Task { await setActive(v) } })) {
                                Text("None").tag(String?.none)
                                ForEach(l.personas) { p in Text(title(p)).tag(String?.some(p.id)) }
                            }.labelsHidden().frame(width: 220)
                        }
                    }
                    SettingsGroup("Personas") {
                        ForEach(l.personas) { p in
                            SettingRow(title(p), subtitle: p.builtin ? "Built in · temperature \(String(format: "%.1f", p.temperature))" : summary(p)) {
                                Button(p.builtin ? "View" : "Edit") { editing = p }.buttonStyle(GlassButtonStyle())
                            }
                        }
                        SettingBlock { Button { creating = true } label: { Label("New persona…", systemImage: "plus") }.buttonStyle(.link) }
                    }
                } else { ProgressView().controlSize(.small) }
                if let error { SettingStatus(text: error, kind: .bad) }
            }
            .padding(.horizontal, 28).padding(.bottom, 24)
            .frame(maxWidth: 760, alignment: .leading)
        }
        .task { await refresh() }
        .sheet(item: $editing) { p in PersonaEditor(existing: p) { await refresh() } }
        .sheet(isPresented: $creating) { PersonaEditor(existing: nil) { await refresh() } }
    }

    private func title(_ p: PersonaRecord) -> String { p.characterName.isEmpty ? p.name : p.characterName }
    private func summary(_ p: PersonaRecord) -> String {
        let notes = p.personaMemory.isEmpty ? "no notes yet" : "\(p.personaMemory.split(separator: "\n").count) continuity notes"
        return "Yours · temperature \(String(format: "%.1f", p.temperature)) · \(notes)"
    }
    private func refresh() async {
        do { list = try await model.bridge?.personas(); error = nil } catch { self.error = error.localizedDescription }
    }
    private func setActive(_ id: String?) async {
        do { try await model.bridge?.setActivePersona(id); await refresh() } catch { self.error = error.localizedDescription }
    }
}

private struct PersonaEditor: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let existing: PersonaRecord?
    let saved: () async -> Void
    @State private var name = ""
    @State private var prompt = ""
    @State private var temperature = 0.7
    @State private var health = false
    @State private var expandModel: String?
    @State private var busy = false
    @State private var error: String?
    private var readOnly: Bool { existing?.builtin == true }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(existing == nil ? "New persona" : (readOnly ? existing!.name : "Edit persona")).font(.title3.bold())
            TextField("Name, e.g. Socrates", text: $name).textFieldStyle(.roundedBorder).disabled(readOnly)
            HStack {
                Text("Instructions").font(.caption).foregroundStyle(.secondary)
                Spacer()
                if !readOnly {
                    ModelRefPicker(title: "Model to write it", selection: $expandModel)
                    Button { Task { await expand() } } label: { Label("Write it for me", systemImage: "wand.and.stars") }
                        .buttonStyle(GlassButtonStyle()).disabled(busy || expandModel == nil || (name.isEmpty && prompt.isEmpty))
                }
            }
            TextEditor(text: $prompt).frame(minHeight: 160).glassEditor(minHeight: 160).disabled(readOnly)
            HStack {
                Text("Creativity").font(.caption).foregroundStyle(.secondary)
                Slider(value: $temperature, in: 0...1.5, step: 0.1).frame(width: 220).disabled(readOnly)
                Text(String(format: "%.1f", temperature)).monospacedDigit().font(.caption)
                Spacer()
                Toggle("Health notes", isOn: $health).toggleStyle(.switch).disabled(readOnly)
                    .help("Keep cautious medical continuity notes (diagnoses, medications, allergies) instead of general ones")
            }
            if let p = existing, !p.personaMemory.isEmpty {
                Text("Continuity notes").font(.caption).foregroundStyle(.secondary)
                ScrollView { Text(p.personaMemory).font(.caption).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }.frame(maxHeight: 100)
                Button("Clear notes") { Task { try? await model.bridge?.clearPersonaMemory(p.id); await saved(); dismiss() } }.buttonStyle(.link)
            }
            if let error { SettingStatus(text: error, kind: .bad) }
            HStack {
                if let p = existing, !p.builtin {
                    Button("Delete", role: .destructive) { Task { try? await model.bridge?.deletePersona(p.id); await saved(); dismiss() } }
                }
                Spacer()
                Button(readOnly ? "Done" : "Cancel") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(GlassButtonStyle())
                if !readOnly {
                    Button("Save") { Task { await save() } }.keyboardShortcut(.defaultAction).buttonStyle(GlassButtonStyle(prominent: true))
                        .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty || busy)
                }
            }
        }
        .padding(24).frame(width: 560)
        .onAppear {
            if let p = existing {
                name = p.characterName.isEmpty ? p.name : p.characterName; prompt = p.systemPrompt; temperature = p.temperature; health = p.personaMemorySchema == "health"
            }
        }
    }

    private func expand() async {
        guard let m = expandModel, let c = model.bridge else { return }
        busy = true; defer { busy = false }
        do { prompt = try await c.expandPersona(model: m, name: name, notes: prompt) } catch { self.error = error.localizedDescription }
    }

    private func save() async {
        guard let c = model.bridge else { return }
        busy = true; defer { busy = false }
        do {
            try await c.savePersona(.init(id: existing?.id, name: name, systemPrompt: prompt, temperature: temperature,
                                          maxTokens: existing?.maxTokens ?? 4096, personaMemorySchema: health ? "health" : "general"))
            await saved(); dismiss()
        } catch { self.error = error.localizedDescription }
    }
}
