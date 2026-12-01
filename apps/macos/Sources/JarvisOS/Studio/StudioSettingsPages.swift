// SPDX-License-Identifier: Apache-2.0
// Settings pages for the agent studio: system prompt (+ project context files), learned profile, WhatsApp, terminal backends
// and scripts, subscriptions. One page per feature, built from the shared settings components.
import SwiftUI
import AppKit
import CoreImage.CIFilterBuiltins
import JarvisCore

// MARK: - System prompt + project context files

struct SystemPromptSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var state: PromptState?
    @State private var draft = ""
    @State private var showPreview = false
    @State private var info: String?
    @State private var error: String?

    var body: some View {
        SettingsPageScaffold(.systemPrompt) {
            if let s = state {
                SettingsGroup(footer: "Sent first in every chat, before your profile and instructions (which win if they disagree). {today} becomes today's date. Stored as \(s.path).") {
                    SettingToggleRow(title: "Use the system prompt", subtitle: s.customised ? "Your edited version" : "The built-in default",
                                     isOn: Binding(get: { s.config.enabled }, set: { v in configure(.init(enabled: v)) }))
                    SettingBlock {
                        TextEditor(text: $draft).font(.system(.callout, design: .monospaced)).frame(minHeight: 320)
                            .padding(6).background(Color.white.opacity(0.04), in: RoundedRectangle(cornerRadius: 8))
                        HStack {
                            Text("\(draft.count) characters · about \(Int(Double(draft.count) / 3.2)) tokens").font(.caption).foregroundStyle(.secondary)
                            Spacer()
                            Button("Reset to default") { Task { await apply { try await model.bridge?.resetStudioPrompt() }; info = "Back to the default." } }.buttonStyle(.link)
                            Button("Save") { Task { await apply { try await model.bridge?.saveStudioPrompt(draft) }; info = "Saved." } }
                                .buttonStyle(GlassButtonStyle()).disabled(draft == s.text)
                        }
                    }
                }
                SettingsGroup("Project context files", footer: "AGENTS.md, CLAUDE.md, .hermes.md or .cursorrules in this folder shape the chat (first kind found wins). Files that try to give the model orders are blocked, and the size follows the model's context window.") {
                    SettingToggleRow(title: "Use project context files", subtitle: nil, isOn: Binding(get: { s.config.contextFiles }, set: { v in configure(.init(contextFiles: v)) }))
                    SettingRow("Active project folder", subtitle: s.config.projectFolder.isEmpty ? "None" : s.config.projectFolder) {
                        HStack {
                            Button("Choose…") { pickFolder { f in configure(.init(projectFolder: f)) } }.buttonStyle(GlassButtonStyle())
                            if !s.config.projectFolder.isEmpty { Button("Clear") { configure(.init(projectFolder: "")) }.buttonStyle(.link) }
                        }
                    }
                    ForEach(s.contextFiles) { f in
                        SettingRow(f.label, subtitle: "\(f.status) · \(f.chars) characters") { Image(systemName: f.loaded ? "checkmark.circle.fill" : "circle").foregroundStyle(f.loaded ? .green : .secondary) }
                    }
                }
                SettingsGroup("What the model receives") {
                    SettingRow("Composed start of the system message", subtitle: s.parts.map { "\($0.key.replacingOccurrences(of: "_", with: " ")): \($0.value)" }.sorted().joined(separator: " · ")) {
                        Button(showPreview ? "Hide" : "Show") { showPreview.toggle() }.buttonStyle(GlassButtonStyle())
                    }
                    if showPreview { SettingBlock { Text(s.preview).font(.system(.caption, design: .monospaced)).textSelection(.enabled) } }
                }
                Text("Each specialist agent can add to this prompt or replace it: Agents → Edit.").font(.caption).foregroundStyle(.secondary)
            } else { ProgressView().controlSize(.small) }
            if let info { SettingStatus(text: info, kind: .good) }
            if let error { SettingStatus(text: error, kind: .bad) }
        }
        .task { await apply { try await model.bridge?.studioPrompt() } }
    }
    private func configure(_ p: BridgeClient.PromptConfigPatch) { Task { await apply { try await model.bridge?.configureStudioPrompt(p) } } }
    private func apply(_ op: () async throws -> PromptState?) async {
        do { if let s = try await op() { state = s; draft = s.text }; error = nil } catch { self.error = error.localizedDescription; info = nil }
    }
}

// MARK: - Learned profile (inferred, viewable, editable)

struct LearnedProfileSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var st: UserModelState?
    @State private var newTrait = ""
    @State private var busy = false
    @State private var info: String?
    @State private var error: String?

    var body: some View {
        SettingsPageScaffold(.learnedProfile) {
            SettingsGroup(footer: "A model on this Mac reads only your own recent messages and writes short facts about how you like to work. Nothing here leaves the Mac; your Profile always wins.") {
                SettingToggleRow(title: "Learn from my chats", subtitle: lastRun, isOn: Binding(get: { st?.settings.auto ?? true }, set: { v in Task { st = try? await model.bridge?.setUserModel(auto: v) } }))
                SettingToggleRow(title: "Use it in answers", subtitle: nil, isOn: Binding(get: { st?.settings.includeInChat ?? true }, set: { v in Task { st = try? await model.bridge?.setUserModel(includeInChat: v) } }))
                SettingRow("Update now") { Button(busy ? "Learning…" : "Learn") { learn() }.buttonStyle(GlassButtonStyle()).disabled(busy) }
            }
            SettingsGroup("What ArjunOS believes about you") {
                ForEach(st?.traits ?? []) { t in TraitRow(trait: t) { st = try? await model.bridge?.userModel() } }
                if st?.traits.isEmpty ?? true { SettingBlock { Text("Nothing yet.").foregroundStyle(.secondary) } }
                SettingRow("Add your own") {
                    HStack {
                        TextField("e.g. Prefers metric units", text: $newTrait).glassField().frame(width: 260)
                        Button("Add") { Task { do { _ = try await model.bridge?.addTrait(newTrait); newTrait = ""; st = try await model.bridge?.userModel() } catch { self.error = error.localizedDescription } } }
                            .buttonStyle(GlassButtonStyle()).disabled(newTrait.isEmpty)
                    }
                }
            }
            if let info { SettingStatus(text: info, kind: .good) }
            if let error { SettingStatus(text: error, kind: .bad) }
        }
        .task { st = try? await model.bridge?.userModel() }
    }
    private var lastRun: String { st?.lastRun.map { "Last updated " + Date(timeIntervalSince1970: $0).formatted(.relative(presentation: .named)) } ?? "Not run yet" }
    private func learn() {
        busy = true
        Task {
            do { let r = try await model.bridge?.learnUserModel(); info = r?.note ?? "\(r?.added ?? 0) new, \(r?.confirmed ?? 0) confirmed."; st = try await model.bridge?.userModel(); error = nil }
            catch { self.error = error.localizedDescription }
            busy = false
        }
    }
}

private struct TraitRow: View {
    @Environment(AppModel.self) private var model
    let trait: Trait
    let changed: () async -> Void
    @State private var editing = false
    @State private var text = ""
    var body: some View {
        SettingRow(trait.text, subtitle: "\(trait.category) · \(trait.source == "user" ? "added by you" : "inferred, seen \(trait.evidence)×, \(Int(trait.confidence * 100))% sure")") {
            HStack(spacing: 6) {
                if editing {
                    TextField("", text: $text).glassField().frame(width: 200)
                    Button("Save") { Task { _ = try? await model.bridge?.editTrait(trait.id, text: text); editing = false; await changed() } }.buttonStyle(.link)
                } else {
                    Button { Task { _ = try? await model.bridge?.editTrait(trait.id, pinned: !(trait.pinned ?? false)); await changed() } } label: {
                        Image(systemName: trait.pinned == true ? "pin.fill" : "pin") }.buttonStyle(.borderless).help("Always use this")
                    Button("Edit") { text = trait.text; editing = true }.buttonStyle(.link)
                    Button("Wrong") { Task { try? await model.bridge?.rejectTrait(trait.id); await changed() } }.buttonStyle(.link).help("Remove it and never infer it again")
                }
            }
        }
    }
}

// MARK: - WhatsApp

struct WhatsAppSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var st: WhatsAppStatus?
    @State private var numbers = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        SettingsPageScaffold(.whatsapp) {
            SettingStatus(text: "WhatsApp-Web bridges are unofficial: ArjunOS links to your account as an extra device through the open-source Baileys library, which WhatsApp's terms do not cover. Use it at your own risk.", kind: .warning)
            if let s = st {
                SettingsGroup(footer: "Only your own “Message yourself” chat and the numbers below can talk to ArjunOS. Groups and everyone else are ignored. Every message is treated as untrusted, and anything risky still waits for your approval here on the Mac.") {
                    SettingToggleRow(title: "I understand, allow the WhatsApp bridge", subtitle: nil,
                                     isOn: Binding(get: { s.consented }, set: { v in Task { await set { try await model.bridge?.setWhatsApp(consented: v, allowed: nil) } } }))
                    SettingToggleRow(title: "Chat with ArjunOS from WhatsApp", subtitle: stateText(s),
                                     isOn: Binding(get: { s.enabled }, set: { v in Task { await set { try await model.bridge?.setWhatsApp(enabled: v) } } }))
                        .disabled(!s.consented || !s.installed || s.offline)
                    SettingToggleRow(title: "Stay connected all the time", subtitle: "Off: WhatsApp connects only while ArjunOS scans for knowledge (messages sent meanwhile are answered then). On: replies right away, uses about 120 MB.",
                                     isOn: Binding(get: { s.alwaysOn ?? false }, set: { v in Task { await set { try await model.bridge?.setWhatsApp(alwaysOn: v) } } }))
                        .disabled(!s.enabled || s.offline)
                    SettingRow("Your other numbers", subtitle: "Optional, international form, comma-separated (e.g. +4915112345678).") {
                        HStack {
                            TextField("+…", text: $numbers).glassField().frame(width: 220)
                            Button("Save") { Task { await set { try await model.bridge?.setWhatsApp(allowed: numbers.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }) } } }
                                .buttonStyle(GlassButtonStyle())
                        }
                    }
                }
                if !s.installed {
                    SettingsGroup("Set up", footer: "Installs the bridge's packages from npm into ArjunOS's own folder (about 30 MB). Needs Node.js." + (s.node ? "" : " Node.js was not found: install it from nodejs.org or with Homebrew.")) {
                        SettingRow("WhatsApp bridge") {
                            Button(busy ? "Installing…" : "Download and install") { install() }.buttonStyle(GlassButtonStyle()).disabled(busy || !s.consented || !s.node || s.offline)
                        }
                    }
                }
                if let qr = s.qr, s.running {
                    SettingsGroup("Pair your phone", footer: "On your phone: WhatsApp → Settings → Linked devices → Link a device, then scan this code.") {
                        SettingBlock { if let img = QRCode.image(qr) { Image(nsImage: img).interpolation(.none).resizable().frame(width: 220, height: 220) } }
                    }
                }
                if s.running && s.state == "connected" {
                    SettingsGroup("Connected", footer: "Voice notes are transcribed on this Mac" + (s.ffmpeg ? "." : " once ffmpeg is installed (brew install ffmpeg).") + " Routines can also send their results here (Agents → Routine).") {
                        SettingRow("Linked as \(s.me.map { "+" + $0 } ?? "your account")", subtitle: "\(s.handled) message(s) answered") {
                            Button("Unlink") { Task { await set { try await model.bridge?.logoutWhatsApp() } } }.buttonStyle(GlassButtonStyle())
                        }
                    }
                }
                if let m = s.message { SettingStatus(text: m, kind: s.state == "connected" || s.state == "qr" ? .good : (s.running ? .info : .warning)) }
                if let e = s.error, s.message?.contains(e) != true { SettingStatus(text: e, kind: .warning) }
            } else { ProgressView().controlSize(.small) }
            if let error { SettingStatus(text: error, kind: .bad) }
        }
        .task {
            while !Task.isCancelled {
                if let s = try? await model.bridge?.whatsapp() { st = s; if numbers.isEmpty { numbers = s.allowed.map { "+" + $0 }.joined(separator: ", ") } }
                try? await Task.sleep(for: .seconds(st?.qr != nil ? 2 : 6))
            }
        }
    }
    private func stateText(_ s: WhatsAppStatus) -> String {
        if s.offline { return "Offline mode is on." }
        if !s.installed { return "Install the bridge first." }
        return s.running ? "Bridge running · \(s.state)" : "Off"
    }
    private func set(_ op: () async throws -> WhatsAppStatus?) async {
        do { st = try await op(); error = nil } catch { self.error = error.localizedDescription }
    }
    private func install() {
        busy = true
        Task { await set { try await model.bridge?.installWhatsApp() }; busy = false }
    }
}

enum QRCode {
    static func image(_ text: String) -> NSImage? {
        let f = CIFilter.qrCodeGenerator(); f.message = Data(text.utf8); f.correctionLevel = "M"
        guard let out = f.outputImage?.transformed(by: CGAffineTransform(scaleX: 8, y: 8)) else { return nil }
        let rep = NSCIImageRep(ciImage: out); let img = NSImage(size: rep.size); img.addRepresentation(rep); return img
    }
}

// MARK: - Terminal backends + scripts

struct ExecutionSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var be: BackendSettings?
    @State private var studio: StudioSettings?
    @State private var check: CheckResult?
    @State private var error: String?

    var body: some View {
        SettingsPageScaffold(.execution) {
            if var b = be {
                SettingsGroup(footer: "Whatever runs the commands, each one is still shown to you and needs your approval, and deleting or administrator commands are refused.") {
                    SettingRow("Run terminal commands") {
                        DropdownPicker(options: [
                            SettingOption(value: "local", title: "On this Mac (sandbox)", subtitle: "The built-in macOS sandbox with a short list of programs."),
                            SettingOption(value: "docker", title: "In a Docker container", subtitle: "No network by default, all capabilities dropped, only the workspace folder mounted."),
                            SettingOption(value: "ssh", title: "On another computer (SSH)", subtitle: "Uses your own SSH keys. ArjunOS never stores SSH passwords."),
                        ], selection: Binding(get: { b.backend }, set: { v in b.backend = v; save(b) }))
                    }
                    if b.backend == "docker" {
                        SettingRow("Image") { TextField("python:3.12-slim", text: Binding(get: { b.dockerImage }, set: { b.dockerImage = $0; be = b })).glassField().frame(width: 220).onSubmit { save(b) } }
                        SettingToggleRow(title: "Allow network in the container", subtitle: "Off keeps the container offline.", isOn: Binding(get: { b.dockerNetwork }, set: { v in b.dockerNetwork = v; save(b) }))
                    }
                    if b.backend == "ssh" || !b.sshTarget.isEmpty {
                        SettingRow("SSH target", subtitle: "user@host") { TextField("me@server.local", text: Binding(get: { b.sshTarget }, set: { b.sshTarget = $0; be = b })).glassField().frame(width: 220).onSubmit { save(b) } }
                        SettingRow("Remote folder") { TextField("~/arjunos-work", text: Binding(get: { b.sshDir }, set: { b.sshDir = $0; be = b })).glassField().frame(width: 220).onSubmit { save(b) } }
                    }
                    SettingRow("Check it works", subtitle: check?.detail) { Button("Check") { Task { check = try? await model.bridge?.checkBackend() } }.buttonStyle(GlassButtonStyle()) }
                }
            }
            SettingsGroup("Scripts (programmatic tool use)", footer: "The model may write one short Python script that calls several tools at once. You approve the whole script first; it runs in the macOS sandbox with no network, and every tool call it makes still goes through ArjunOS's permission rules.") {
                SettingToggleRow(title: "Let the model run scripts", subtitle: nil,
                                 isOn: Binding(get: { studio?.scripts ?? false }, set: { v in Task { studio = try? await model.bridge?.updateStudioSettings(.init(scripts: v)) } }))
            }
            if let error { SettingStatus(text: error, kind: .bad) }
        }
        .task { be = try? await model.bridge?.backends(); studio = try? await model.bridge?.studioSettings() }
    }
    private func save(_ b: BackendSettings) {
        Task { do { be = try await model.bridge?.updateBackends(b); check = nil; error = nil } catch { self.error = error.localizedDescription } }
    }
}

// MARK: - Subscriptions (Claude Code / Codex CLIs)

struct SubscriptionsSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var subs: Subscriptions?
    @State private var studio: StudioSettings?
    var body: some View {
        SettingsPageScaffold(.subscriptions) {
            SettingsGroup(footer: "\(AppName.current) starts the Claude Code or Codex program you already signed in to, so your existing subscription is used. It never reads or copies their login. Their own tools are switched off; answers come from Anthropic or OpenAI, like any hosted model.") {
                ForEach(subs?.clis ?? []) { c in
                    SettingToggleRow(title: c.label, subtitle: c.detail,
                                     isOn: Binding(get: { c.enabled ?? false }, set: { v in Task {
                                         studio = try? await model.bridge?.updateStudioSettings(c.id == "claude" ? .init(cliClaude: v) : .init(cliCodex: v))
                                         subs = try? await model.bridge?.subscriptions(); await model.rescan(force: true) } }))
                        .disabled(!c.installed)
                }
            }
            SettingsGroup(footer: "Off: these models get no memories, profile, project files or learned facts, only the chat itself.") {
                SettingToggleRow(title: "Share my personal context with them", subtitle: nil,
                                 isOn: Binding(get: { subs?.sharePersonal ?? false }, set: { v in Task { studio = try? await model.bridge?.updateStudioSettings(.init(cliSharePersonal: v)); subs = try? await model.bridge?.subscriptions() } }))
            }
            Text("Switched-on subscriptions appear in the model menu of the composer.").font(.caption).foregroundStyle(.secondary)
        }
        .task { subs = try? await model.bridge?.subscriptions() }
    }
}
