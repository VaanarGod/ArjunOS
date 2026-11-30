// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import JarvisCore

/// Connection diagnostics and Tailscale setup. Everything here only reads the iPhone's own network and asks the Mac's
/// companion server; nothing runs on the Mac from the phone (Tailscale commands live in the Mac's Settings → Tailscale).
struct TailscaleHelpView: View {
    @Environment(PhoneModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @State private var checking = false
    @State private var checks: [Check] = []

    struct Check: Identifiable { let id = UUID(); var title: String; var ok: Bool?; var detail: String }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    ForEach(checks) { c in
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: c.ok == true ? "checkmark.circle.fill" : (c.ok == false ? "xmark.circle.fill" : "minus.circle"))
                                .foregroundStyle(c.ok == true ? PhoneTheme.good : (c.ok == false ? PhoneTheme.bad : PhoneTheme.muted))
                            VStack(alignment: .leading, spacing: 2) { Text(c.title); Text(c.detail).font(.caption).foregroundStyle(.secondary) }
                        }
                    }
                    Button(checking ? "Checking…" : "Run the checks again") { Task { await run() } }.disabled(checking)
                } header: { Text("Diagnostics") } footer: { Text(advice) }

                Section("Use ArjunOS away from home") {
                    step(1, "Install Tailscale on your Mac and this iPhone, and sign in to the same account on both.")
                    step(2, "On the iPhone, open Tailscale and switch it on. iOS shows a VPN badge while it's connected.")
                    step(3, "On the Mac, open ArjunOS → Settings → Tailscale and check it says Connected. Turn on Start Tailscale when ArjunOS opens.")
                    step(4, "In Settings → Remote access on the Mac, choose the Tailscale address (100.x.y.z) and pair this iPhone again with the new code.")
                    Button { openURL(URL(string: "https://apps.apple.com/app/tailscale/id1470499037")!) } label: { Label("Get Tailscale for iPhone", systemImage: "arrow.down.app") }
                }
                Section("What the phone can do") {
                    Text("This iPhone talks to your Mac over the network only. It can't run commands on the Mac. To start, stop or check Tailscale on the Mac, use ArjunOS → Settings → Tailscale there; changes ask for your approval first.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Connection help").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
            .task { await run() }
        }
    }

    private func step(_ n: Int, _ t: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Text("\(n)").font(.caption.bold()).frame(width: 22, height: 22).background(PhoneTheme.accent.opacity(0.3), in: Circle())
            Text(t).font(.subheadline)
        }
    }

    private var advice: String {
        if !model.network.satisfied { return "This iPhone has no network. Turn on Wi-Fi or cellular data." }
        if model.pairedOverTailscale && model.network.tailscaleAddress == nil { return "You paired using the Mac's Tailscale address, but Tailscale isn't on on this iPhone. Open the Tailscale app and connect." }
        if !model.pairedOverTailscale && !model.network.wifi { return "You paired using the Mac's Wi-Fi address, which only works on the same Wi-Fi. Join that Wi-Fi, or pair again with the Tailscale address to use it anywhere." }
        if case .offline = model.link { return "The network looks fine, so check on the Mac that ArjunOS is open and Settings → Remote access is on. The Mac must be awake." }
        if model.link == .unauthorized { return "The Mac removed this iPhone. Pair it again from Settings → Remote access on the Mac." }
        return "Everything looks good."
    }

    private func run() async {
        checking = true; defer { checking = false }
        model.network.refreshTunnel()
        let n = model.network
        var out: [Check] = [
            Check(title: "Network on this iPhone", ok: n.satisfied, detail: n.summary),
            Check(title: "Tailscale on this iPhone", ok: n.tailscaleAddress != nil ? true : (model.pairedOverTailscale ? false : nil),
                  detail: n.tailscaleAddress.map { "Connected as \($0)" } ?? (n.vpnActive ? "A VPN is on, but it isn't Tailscale" : "Not connected")),
            Check(title: "Paired address", ok: model.pairing != nil,
                  detail: model.pairing.map { "\($0.host):\($0.port) " + (model.pairedOverTailscale ? "(Tailscale: works anywhere)" : "(Wi-Fi: home only)") } ?? "Not paired"),
        ]
        await model.connect()
        out.append(Check(title: "ArjunOS on the Mac answers", ok: model.link.isOnline,
                         detail: model.link.isOnline ? "Connected as \(model.macName ?? "this iPhone")" : { if case .offline(let m) = model.link { return m }; return model.link.title }()))
        if let ts = model.status?.tailscale {
            out.append(Check(title: "Tailscale on the Mac", ok: ts.installed == true ? ts.state == "connected" : nil,
                             detail: ts.installed == true ? (ts.detail ?? ts.state ?? "") + (ts.ips?.first.map { " · \($0)" } ?? "") : "Not installed on the Mac"))
        }
        withAnimation { checks = out }
    }
}
