// SPDX-License-Identifier: Apache-2.0
// Settings → Tailscale: status of this Mac on the tailnet, start at launch, diagnostics and a command panel.
// Every command is a fixed one from the bridge (workspace/tailscale.py); it's shown before it runs, and the ones that change
// the system (connect, disconnect, quit the app) need an approval each time. Loads only when the page is opened.
import SwiftUI
import AppKit
import JarvisCore

@MainActor @Observable
final class TailscaleModel {
    var status: TailscaleStatus?
    var commands: [TailscaleCommand] = []
    var peer = ""
    var running: String?
    var output: [(command: String, text: String, ok: Bool)] = []
    var confirm: (cmd: TailscaleCommand, result: TailscaleRunResult)?
    var error: String?

    func refresh(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do {
            async let s = c.tailscaleStatus(); async let cmds = c.tailscaleCommands()
            status = try await s; commands = try await cmds; error = nil
            if peer.isEmpty { peer = status?.peers?.first(where: \.online)?.name ?? "" }
        } catch { self.error = error.localizedDescription }
    }

    func setAutostart(_ app: AppModel, _ on: Bool) async {
        guard let c = app.bridge else { return }
        do { status = try await c.setTailscale(autostart: on) } catch { self.error = error.localizedDescription }
    }

    func run(_ app: AppModel, _ cmd: TailscaleCommand, approvalId: String? = nil) async {
        guard let c = app.bridge, running == nil else { return }
        running = cmd.id; defer { running = nil }
        do {
            let r = try await c.runTailscale(cmd.id, peer: cmd.needsPeer ? peer : "", approvalId: approvalId)
            if r.needsApproval == true { confirm = (cmd, r); return }
            output.insert((r.command, (r.output ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "(no output, exit \(r.exitCode ?? 0))" : r.output ?? "", r.ok ?? false), at: 0)
            if output.count > 8 { output.removeLast() }
            error = nil
        } catch { self.error = error.localizedDescription }
        if cmd.id != "status" { await refresh(app) }
    }

    func approve(_ app: AppModel, _ yes: Bool) async {
        guard let p = confirm, let id = p.result.approvalId, let c = app.bridge else { confirm = nil; return }
        confirm = nil
        do {
            try await c.resolveApproval(id, approve: yes)
            if yes { await run(app, p.cmd, approvalId: id) }
        } catch { self.error = error.localizedDescription }
    }
}

struct TailscaleSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var ts = TailscaleModel()

    var body: some View {
        @Bindable var t = ts
        SettingsPageScaffold(.tailscale) {
            SettingsGroup("This Mac", footer: "Tailscale gives your iPhone an encrypted way to reach this Mac from anywhere. Install it on both and sign in to the same account, then pair the phone in Settings → Remote access using the Tailscale address.") {
                if let s = ts.status {
                    SettingRow("Status", subtitle: s.detail) {
                        Label(s.title, systemImage: s.connected ? "checkmark.circle.fill" : (s.installed ? "exclamationmark.circle.fill" : "xmark.circle"))
                            .foregroundStyle(s.connected ? .green : (s.installed ? .orange : .secondary))
                    }
                    if let ips = s.ips, !ips.isEmpty {
                        SettingRow("Addresses", subtitle: s.dnsName) { Text(ips.joined(separator: "  ")).font(.callout.monospaced()).textSelection(.enabled) }
                    }
                    if let net = s.tailnet { SettingRow("Tailnet") { Text(net).foregroundStyle(.secondary) } }
                    SettingToggleRow(title: "Start Tailscale when ArjunOS opens",
                                     subtitle: "Opens the Tailscale app in the background if it isn't already running. It never starts a second copy.",
                                     isOn: Binding(get: { ts.status?.autostart ?? true }, set: { on in Task { await ts.setAutostart(model, on) } }))
                    if let a = s.lastAutostart, a.result == "started" || a.result == "failed" {
                        SettingStatus(text: a.result == "started" ? "Started Tailscale when ArjunOS opened." : "Couldn't start Tailscale: \(a.detail ?? "unknown error")", kind: a.result == "started" ? .good : .warning)
                    }
                    if !s.installed {
                        HStack {
                            Spacer()
                            Button("Download Tailscale") { NSWorkspace.shared.open(URL(string: "https://tailscale.com/download/mac")!) }.buttonStyle(GlassButtonStyle(prominent: true))
                        }
                    }
                } else if ts.error == nil {
                    ProgressView().controlSize(.small)
                }
                if let e = ts.error { SettingStatus(text: e, kind: .bad) }
            }

            if let s = ts.status, s.installed {
                if let peers = s.peers, !peers.isEmpty {
                    SettingsGroup("Devices on your tailnet") {
                        ForEach(peers) { p in
                            SettingRow(p.name, subtitle: ([p.os] + p.ips.prefix(1)).filter { !$0.isEmpty }.joined(separator: " · ")) {
                                Text(p.online ? "Online" : "Offline").font(.caption).foregroundStyle(p.online ? .green : .secondary)
                            }
                        }
                    }
                }
                if let h = s.health, !h.isEmpty {
                    SettingsGroup("Diagnostics") { ForEach(h, id: \.self) { SettingStatus(text: $0, kind: .warning) } }
                }
                SettingsGroup("Commands", footer: "Each button runs exactly the command shown, on this Mac only. Commands marked with a lock change your network, so ArjunOS asks you first every time. The assistant can't run these.") {
                    if let peers = s.peers, !peers.isEmpty, ts.commands.contains(where: \.needsPeer) {
                        SettingRow("Device to ping") {
                            Picker("", selection: $t.peer) { ForEach(peers) { Text($0.name).tag($0.name) } }.labelsHidden().frame(width: 200)
                        }
                    }
                    ForEach(ts.commands) { cmd in
                        SettingRow(cmd.title, subtitle: cmd.needsPeer ? cmd.command.replacingOccurrences(of: "<device>", with: ts.peer.isEmpty ? "<device>" : ts.peer) : cmd.command) {
                            HStack(spacing: 6) {
                                if cmd.changesSystem { Image(systemName: "lock.fill").font(.caption).foregroundStyle(.orange).help("Asks before it runs") }
                                if ts.running == cmd.id { ProgressView().controlSize(.small) }
                                Button("Run") { Task { await ts.run(model, cmd) } }
                                    .buttonStyle(GlassButtonStyle())
                                    .disabled(ts.running != nil || (cmd.needsPeer && ts.peer.isEmpty))
                            }
                        }
                    }
                    ForEach(Array(ts.output.enumerated()), id: \.offset) { _, o in
                        VStack(alignment: .leading, spacing: 4) {
                            Text("$ " + o.command).font(.caption.monospaced().weight(.semibold)).foregroundStyle(o.ok ? Color.primary : Color.orange)
                            ScrollView { Text(o.text).font(.caption.monospaced()).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                                .frame(maxHeight: 160)
                        }
                        .padding(10).background(.black.opacity(0.18), in: RoundedRectangle(cornerRadius: 8))
                    }
                    HStack { Spacer(); Button("Refresh") { Task { await ts.refresh(model) } }.buttonStyle(GlassButtonStyle()) }
                }
            }
        }
        .task { await ts.refresh(model) }
        .alert("Run this command?", isPresented: Binding(get: { ts.confirm != nil }, set: { _ in })) {
            Button("Run") { Task { await ts.approve(model, true) } }
            Button("Cancel", role: .cancel) { Task { await ts.approve(model, false) } }
        } message: {
            Text("\(ts.confirm?.cmd.title ?? "")\n\n\(ts.confirm?.result.command ?? "")\n\nThis changes this Mac's network connection.")
        }
    }
}
