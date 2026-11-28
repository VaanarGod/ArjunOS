// SPDX-License-Identifier: AGPL-3.0-only
// Workspace features ported from Odysseus (github.com/odysseus-dev/odysseus, AGPL-3.0). See NOTICE.
import SwiftUI
import AppKit
import JarvisCore

/// State for Settings → Cloud models. Keys go straight to the bridge, which keeps them in the macOS Keychain.
@MainActor @Observable
final class CloudSettingsModel {
    var status: CloudStatus?
    var busy: String?                      // provider id being changed
    var message: [String: (text: String, good: Bool)] = [:]
    var error: String?

    func refresh(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do { status = try await c.cloudStatus(); error = nil } catch { self.error = error.localizedDescription }
    }

    func connect(_ app: AppModel, _ p: CloudProvider, key: String, baseURL: String? = nil, label: String? = nil) async {
        guard let c = app.bridge else { return }
        busy = p.id; defer { busy = nil }
        do {
            let r = try await c.connectCloud(p.id, apiKey: key.trimmingCharacters(in: .whitespacesAndNewlines), baseURL: baseURL, label: label)
            message[p.id] = r.test.ok ? ("Connected. \(r.test.models ?? 0) models available.", true)
                                      : ("Saved, but the test failed: \(r.test.error?.message ?? "unknown error")", false)
        } catch { message[p.id] = (error.localizedDescription, false) }
        await refresh(app); await app.rescan(force: true)
    }

    func test(_ app: AppModel, _ p: CloudProvider) async {
        guard let c = app.bridge else { return }
        busy = p.id; defer { busy = nil }
        do {
            let t = try await c.testCloud(p.id)
            message[p.id] = t.ok ? ("Working. \(t.models ?? 0) models available.", true) : (t.error?.message ?? "The test failed.", false)
        } catch { message[p.id] = (error.localizedDescription, false) }
    }

    func setEnabled(_ app: AppModel, _ p: CloudProvider, _ on: Bool) async {
        guard let c = app.bridge else { return }
        do { try await c.setCloudEnabled(p.id, on) } catch { self.error = error.localizedDescription }
        await refresh(app); await app.rescan(force: true)
    }

    func disconnect(_ app: AppModel, _ p: CloudProvider) async {
        guard let c = app.bridge else { return }
        do { try await c.disconnectCloud(p.id); message[p.id] = nil } catch { self.error = error.localizedDescription }
        await refresh(app); await app.rescan(force: true)
    }

    func setShare(_ app: AppModel, _ on: Bool) async {
        guard let c = app.bridge else { return }
        do { try await c.setCloudSharesPersonalContext(on) } catch { self.error = error.localizedDescription }
        await refresh(app)
    }
}

struct CloudModelsSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var cloud = CloudSettingsModel()
    @State private var keyFor: CloudProvider?
    @State private var addingCustom = false

    var body: some View {
        SettingsPageScaffold(.cloudModels) {
            if let s = cloud.status {
                if s.offlineMode {
                    SettingStatus(text: "Offline mode is on, so hosted models are switched off. Turn it off in Settings → Privacy to use them.", kind: .warning)
                }
                SettingsGroup("Providers", footer: "Local models stay the default. A hosted model is only used when you pick it in the model menu. Keys are stored in your Mac's Keychain.") {
                    ForEach(s.providers) { p in row(p, offline: s.offlineMode) }
                    SettingBlock {
                        Button { addingCustom = true } label: { Label("Add another OpenAI-compatible provider…", systemImage: "plus") }
                            .buttonStyle(.link).disabled(s.offlineMode)
                    }
                }
                SettingsGroup("Privacy", footer: "Hosted models never get computer control, your personal knowledge base or your Obsidian vault.") {
                    SettingToggleRow(title: "Share my profile and memories with hosted models",
                                     subtitle: "Off: a hosted model sees only the chat itself. On: it also gets your profile and the memories that match your question.",
                                     isOn: Binding(get: { s.sharePersonalContext }, set: { v in Task { await cloud.setShare(model, v) } }))
                }
            } else if let e = cloud.error {
                SettingStatus(text: e, kind: .bad)
            } else {
                ProgressView().controlSize(.small)
            }
            SubscriptionsSettingsPage().embeddedSettings()        // merged: Subscriptions (Claude Code / Codex)
        }
        .task { await cloud.refresh(model) }
        .sheet(item: $keyFor) { p in CloudKeySheet(provider: p) { key in Task { await cloud.connect(model, p, key: key) } } }
        .sheet(isPresented: $addingCustom) {
            CloudCustomSheet { id, label, url, key in
                let p = CloudProvider(id: id, label: label, baseUrl: url, kind: "openai", keyUrl: "", keyPrefix: "", connected: false, enabled: true)
                Task { await cloud.connect(model, p, key: key, baseURL: url, label: label) }
            }
        }
    }

    @ViewBuilder private func row(_ p: CloudProvider, offline: Bool) -> some View {
        SettingRow(p.label, subtitle: subtitle(p)) {
            HStack(spacing: 8) {
                if cloud.busy == p.id { ProgressView().controlSize(.small) }
                if p.connected {
                    Toggle("", isOn: Binding(get: { p.enabled }, set: { v in Task { await cloud.setEnabled(model, p, v) } }))
                        .labelsHidden().toggleStyle(.switch).tint(Theme.accent)
                    Menu {
                        Button("Test connection") { Task { await cloud.test(model, p) } }
                        Button("Replace key…") { keyFor = p }
                        Divider()
                        Button("Remove", role: .destructive) { Task { await cloud.disconnect(model, p) } }
                    } label: { Image(systemName: "ellipsis.circle") }.menuStyle(.borderlessButton).fixedSize()
                } else {
                    Button("Add key…") { keyFor = p }.buttonStyle(GlassButtonStyle()).disabled(offline)
                }
            }
        }
    }

    private func subtitle(_ p: CloudProvider) -> String {
        if let m = cloud.message[p.id] { return m.text }
        if p.connected { return p.enabled ? "Connected · shown in the model menu" : "Connected · switched off" }
        return URL(string: p.baseUrl)?.host ?? p.baseUrl
    }
}

/// Asks for one provider's API key. The key is sent to the bridge once and stored in the Keychain; it is never shown again.
private struct CloudKeySheet: View {
    let provider: CloudProvider
    let save: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var key = ""
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("\(provider.label) API key").font(.title3.bold())
            Text("Paste a key from your \(provider.label) account. ArjunOS keeps it in your Mac's Keychain and only sends it to \(URL(string: provider.baseUrl)?.host ?? "the provider").")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            SecureField(provider.keyPrefix.isEmpty ? "API key" : "\(provider.keyPrefix)…", text: $key).textFieldStyle(.roundedBorder)
            if let u = URL(string: provider.keyUrl), !provider.keyUrl.isEmpty {
                Button("Get a key from \(provider.label)") { NSWorkspace.shared.open(u) }.buttonStyle(.link)
            }
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(GlassButtonStyle())
                Button("Save") { save(key); dismiss() }.keyboardShortcut(.defaultAction).buttonStyle(GlassButtonStyle(prominent: true))
                    .disabled(key.trimmingCharacters(in: .whitespacesAndNewlines).count < 8)
            }
        }
        .padding(24).frame(width: 440)
    }
}

/// Any other provider that speaks the OpenAI API over https (Together, a company gateway, ...).
private struct CloudCustomSheet: View {
    let save: (_ id: String, _ label: String, _ url: String, _ key: String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var label = ""
    @State private var url = "https://"
    @State private var key = ""
    private var slug: String {
        let s = label.lowercased().map { $0.isLetter || $0.isNumber ? String($0) : "-" }.joined()
        let t = s.split(separator: "-").joined(separator: "-")
        return "custom-" + String((t.isEmpty ? "provider" : t).prefix(30))
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Add an OpenAI-compatible provider").font(.title3.bold())
            TextField("Name", text: $label).textFieldStyle(.roundedBorder)
            TextField("Base URL, e.g. https://api.example.com/v1", text: $url).textFieldStyle(.roundedBorder)
            SecureField("API key", text: $key).textFieldStyle(.roundedBorder)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(GlassButtonStyle())
                Button("Add") { save(slug, label, url.trimmingCharacters(in: .whitespaces), key); dismiss() }
                    .keyboardShortcut(.defaultAction).buttonStyle(GlassButtonStyle(prominent: true))
                    .disabled(label.isEmpty || !url.hasPrefix("https://") || key.count < 8)
            }
        }
        .padding(24).frame(width: 460)
    }
}
