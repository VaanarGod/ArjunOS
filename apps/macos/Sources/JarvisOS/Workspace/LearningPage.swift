// SPDX-License-Identifier: AGPL-3.0-only
// Workspace features ported from Odysseus (github.com/odysseus-dev/odysseus, AGPL-3.0). See NOTICE.
import SwiftUI
import JarvisCore

@MainActor @Observable
final class LearningModel {
    var status: LearningStatus?
    var skills: [SkillRecord] = []
    var error: String?

    func refresh(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do { status = try await c.learningStatus(); skills = try await c.skills(); error = nil }
        catch { self.error = error.localizedDescription }
    }
    func update(_ app: AppModel, _ p: BridgeClient.LearningPatch) async {
        guard let c = app.bridge else { return }
        do { status = try await c.updateLearning(p) } catch { self.error = error.localizedDescription }
    }
    func run(_ app: AppModel, _ op: @escaping (BridgeClient) async throws -> Void) async {
        guard let c = app.bridge else { return }
        do { try await op(c) } catch { self.error = error.localizedDescription }
        await refresh(app)
    }
}

struct LearningSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var learning = LearningModel()
    @State private var open: SkillRecord?
    @State private var adding = false

    var body: some View {
        SettingsPageScaffold(.learning) {
            if let s = learning.status {
                SettingsGroup("Automatic memory", footer: "Only facts you state about yourself, backed by your own words, are kept. Preferences wait for you to confirm them in Memory.") {
                    SettingToggleRow(title: "Remember facts about me automatically",
                                     subtitle: "After a chat, your model notes up to two lasting facts (your job, city, projects). Nothing that looks like a password or key.",
                                     isOn: bind(s.autoMemory) { .init(autoMemory: $0) })
                }
                SettingsGroup("Skills", footer: "A skill is a short procedure that worked before. Learned skills start as drafts; after a chat where one helped, it's reviewed and published, or rewritten if it fell short.") {
                    SettingToggleRow(title: "Use saved skills in answers", subtitle: "A skill that matches your request is shown to the model as a reference.",
                                     isOn: bind(s.useSkills) { .init(useSkills: $0) })
                    SettingToggleRow(title: "Learn new skills", subtitle: "After a multi-step task that used tools, save what worked.",
                                     isOn: bind(s.autoSkills) { .init(autoSkills: $0) })
                    SettingToggleRow(title: "Review and improve skills after use", subtitle: "Your model grades the skill on the real chat and fixes vague or wrong steps.",
                                     isOn: bind(s.skillReview) { .init(skillReview: $0) })
                }
                SettingsGroup("Skill library") {
                    if learning.skills.isEmpty {
                        SettingBlock { Text("No skills yet. They appear here as \(AppName.current) learns, or add your own.").font(.callout).foregroundStyle(.secondary) }
                    }
                    ForEach(learning.skills) { sk in
                        SettingRow(sk.description.isEmpty ? sk.name : sk.description, subtitle: subtitle(sk)) {
                            HStack(spacing: 8) {
                                badge(sk)
                                Button("Open") { open = sk }.buttonStyle(GlassButtonStyle())
                            }
                        }
                    }
                    SettingBlock {
                        Button { adding = true } label: { Label("New skill…", systemImage: "plus") }.buttonStyle(.link)
                    }
                }
            } else if let e = learning.error {
                SettingStatus(text: e, kind: .bad)
            } else { ProgressView().controlSize(.small) }
        }
        .task { await learning.refresh(model) }
        .sheet(item: $open) { sk in SkillEditorSheet(skill: sk, learning: learning) }
        .sheet(isPresented: $adding) { NewSkillSheet(learning: learning) }
    }

    private func bind(_ value: Bool, _ patch: @escaping (Bool) -> BridgeClient.LearningPatch) -> Binding<Bool> {
        Binding(get: { value }, set: { v in Task { await learning.update(model, patch(v)) } })
    }

    private func subtitle(_ s: SkillRecord) -> String {
        var parts = [s.source == "user" ? "Added by you" : "Learned", "used \(s.uses)×"]
        if let n = s.improvements, n > 0 { parts.append("improved \(n)×") }
        if let sum = s.auditSummary, !sum.isEmpty { parts.append(sum) }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder private func badge(_ s: SkillRecord) -> some View {
        let (text, color): (String, Color) = switch s.status {
            case "published": ("Published", .green)
            case "disabled": ("Off", .secondary)
            default: ("Draft", .orange)
        }
        Text(text).font(.caption.weight(.semibold)).foregroundStyle(color)
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(color.opacity(0.14), in: Capsule())
    }
}

/// View and edit one SKILL.md (frontmatter + When to Use / Procedure / Pitfalls / Verification).
private struct SkillEditorSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let skill: SkillRecord
    let learning: LearningModel
    @State private var text = ""
    @State private var loaded = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(skill.description.isEmpty ? skill.name : skill.description).font(.title3.bold())
            if loaded { TextEditor(text: $text).font(.system(.body, design: .monospaced)).frame(minHeight: 320).glassEditor(monospaced: true, minHeight: 320) }
            else { ProgressView().frame(maxWidth: .infinity, minHeight: 320) }
            if let error { SettingStatus(text: error, kind: .bad) }
            HStack {
                Button("Delete", role: .destructive) { Task { await learning.run(model) { try await $0.deleteSkill(skill.name) }; dismiss() } }
                Spacer()
                if skill.status != "published" {
                    Button("Publish") { Task { await learning.run(model) { _ = try await $0.setSkillStatus(skill.name, "published") }; dismiss() } }.buttonStyle(GlassButtonStyle())
                }
                if skill.status != "disabled" {
                    Button("Turn off") { Task { await learning.run(model) { _ = try await $0.setSkillStatus(skill.name, "disabled") }; dismiss() } }.buttonStyle(GlassButtonStyle())
                }
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(GlassButtonStyle())
                Button("Save") {
                    Task {
                        do { try await model.bridge?.saveSkill(skill.name, markdown: text); await learning.refresh(model); dismiss() }
                        catch { self.error = error.localizedDescription }
                    }
                }.keyboardShortcut(.defaultAction).buttonStyle(GlassButtonStyle(prominent: true)).disabled(!loaded)
            }
        }
        .padding(24).frame(width: 640)
        .task {
            do { text = try await model.bridge?.skill(skill.name).markdown ?? ""; loaded = true }
            catch { self.error = error.localizedDescription }
        }
    }
}

private struct NewSkillSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let learning: LearningModel
    @State private var title = ""
    @State private var when = ""
    @State private var steps = ""
    @State private var tags = ""
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("New skill").font(.title3.bold())
            TextField("Name, e.g. Weekly expense summary", text: $title).textFieldStyle(.roundedBorder)
            TextField("When to use it", text: $when).textFieldStyle(.roundedBorder)
            Text("Steps, one per line").font(.caption).foregroundStyle(.secondary)
            TextEditor(text: $steps).frame(minHeight: 140).glassEditor(minHeight: 140)
            TextField("Tags, separated by commas", text: $tags).textFieldStyle(.roundedBorder)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(GlassButtonStyle())
                Button("Add") {
                    let st = steps.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
                    let tg = tags.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
                    Task { await learning.run(model) { _ = try await $0.addSkill(title: title, whenToUse: when, steps: st, tags: tg) }; dismiss() }
                }.keyboardShortcut(.defaultAction).buttonStyle(GlassButtonStyle(prominent: true))
                 .disabled(title.count < 2 || steps.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(24).frame(width: 480)
    }
}
