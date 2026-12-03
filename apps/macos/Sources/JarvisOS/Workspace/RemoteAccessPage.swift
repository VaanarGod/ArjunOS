// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus's companion pairing page (companion/routes.py: pair form, one-time code, QR). See NOTICE.
import SwiftUI
import CoreImage.CIFilterBuiltins
import JarvisCore

@MainActor @Observable
final class RemoteAccessModel {
    var status: CompanionStatus?
    var pairing: CompanionPairing?
    var deviceName = "My phone"
    var host: String?
    var error: String?
    var busy = false

    func refresh(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do { status = try await c.companionStatus(); if host == nil { host = status?.addresses.first?.host } } catch { self.error = error.localizedDescription }
    }
    func setEnabled(_ app: AppModel, _ on: Bool) async {
        guard let c = app.bridge else { return }
        busy = true; defer { busy = false }
        do { status = try await c.setCompanion(enabled: on); error = nil; if !on { pairing = nil } } catch { self.error = error.localizedDescription }
    }
    func setShare(_ app: AppModel, _ on: Bool) async {
        guard let c = app.bridge, let s = status else { return }
        do { status = try await c.setCompanion(enabled: s.enabled, shareActivity: on); error = nil } catch { self.error = error.localizedDescription }
    }
    func pair(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do { pairing = try await c.pairCompanion(name: deviceName, host: host); error = nil; await refresh(app) } catch { self.error = error.localizedDescription }
    }
    func remove(_ app: AppModel, _ id: String) async {
        guard let c = app.bridge else { return }
        do { try await c.removeCompanionDevice(id) } catch { self.error = error.localizedDescription }
        if pairing?.device.id == id { pairing = nil }
        await refresh(app)
    }

    static func qr(_ text: String) -> NSImage? {
        let f = CIFilter.qrCodeGenerator(); f.message = Data(text.utf8); f.correctionLevel = "M"
        guard let out = f.outputImage?.transformed(by: CGAffineTransform(scaleX: 8, y: 8)),
              let cg = CIContext().createCGImage(out, from: out.extent) else { return nil }
        return NSImage(cgImage: cg, size: NSSize(width: out.extent.width / 2, height: out.extent.height / 2))
    }
}

struct RemoteAccessSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var ra = RemoteAccessModel()

    var body: some View {
        @Bindable var r = ra
        SettingsPageScaffold(.remoteAccess) {
            SettingsGroup("Remote access", footer: "Paired devices can only chat with your models. They can't control your Mac, read files, mail or notes, or run commands. On home Wi-Fi the connection isn't encrypted, so use it only on networks you trust. With Tailscale on both devices it's encrypted and works away from home too.") {
                SettingToggleRow(title: "Let paired phones chat with \(AppName.current)",
                                 subtitle: ra.status.map { "Listens on port \($0.port) on this Mac's Wi-Fi and Tailscale addresses. macOS may ask once to allow incoming connections." },
                                 isOn: Binding(get: { ra.status?.enabled ?? false }, set: { on in Task { await ra.setEnabled(model, on) } }))
                if let e = ra.status?.error { SettingStatus(text: e, kind: .bad) }
                if let s = ra.status, s.enabled, s.running { SettingStatus(text: "On. Open \(s.addresses.first?.url ?? "this Mac's address") on a paired phone.", kind: .good) }
                if let e = ra.error { SettingStatus(text: e, kind: .bad) }
            }
            if let s = ra.status, s.enabled {
                SettingsGroup("On the iPhone app", footer: "Off by default. When on, paired phones can chat with your agents (their instructions only, never their tools) and see the names and states of running crews, agent tasks and reminders. Chat text, mail, files and notes are never shared. Away from home, Tailscale keeps the connection encrypted: see Settings → Tailscale.") {
                    SettingToggleRow(title: "Show my agents and activity on paired phones",
                                     subtitle: "The phone's dashboard and Agents tab use this.",
                                     isOn: Binding(get: { ra.status?.shareActivity ?? false }, set: { on in Task { await ra.setShare(model, on) } }))
                    SettingRow("Tailscale", subtitle: "Encrypted access from anywhere, not just home Wi-Fi.") {
                        Button("Open Tailscale settings") { model.openSettings(.tailscale) }.buttonStyle(GlassButtonStyle()).fixedSize()
                    }
                }
            }
            if let s = ra.status, s.enabled {
                SettingsGroup("Pair a device", footer: "Each code works for one device and is shown once. Scan it in the ArjunOS iPhone app (apps/ios, see its README) or paste the link there. Any other phone can open it in the browser for the simple web app.") {
                    SettingRow("Device name") { TextField("", text: $r.deviceName).textFieldStyle(.plain).glassField().frame(width: 220) }
                    if s.addresses.count > 1 {
                        SettingRow("Address") {
                            Picker("", selection: $r.host) {
                                ForEach(s.addresses, id: \.host) { a in Text(a.host + (a.tailscale ? " (Tailscale)" : " (Wi-Fi)")).tag(Optional(a.host)) }
                            }.labelsHidden().frame(width: 240)
                        }
                    }
                    if s.addresses.isEmpty { SettingStatus(text: "This Mac isn't on Wi-Fi or Tailscale right now.", kind: .warning) }
                    SettingRow("Pairing code", subtitle: "A one-time QR code for the device named above.") {
                        Button("Show pairing code") { Task { await ra.pair(model) } }.buttonStyle(GlassButtonStyle(prominent: true)).fixedSize().disabled(s.addresses.isEmpty)
                    }
                    if let p = ra.pairing {
                        SettingBlock { HStack(alignment: .top, spacing: 16) {
                            if let img = RemoteAccessModel.qr(p.url) { Image(nsImage: img).interpolation(.none).resizable().frame(width: 180, height: 180).background(.white).clipShape(RoundedRectangle(cornerRadius: 8)) }
                            VStack(alignment: .leading, spacing: 6) {
                                Text("Pairing code for \(p.device.name)").font(.headline)
                                Text(p.url).font(.caption.monospaced()).textSelection(.enabled)
                                Text("Shown once. Anyone with this code can chat with your models until you remove the device below.").font(.caption).foregroundStyle(.secondary)
                                Button("Done") { ra.pairing = nil }.buttonStyle(GlassButtonStyle())
                            }
                        } }
                    }
                }
                SettingsGroup("Paired devices") {
                    if s.devices.isEmpty { Text("None yet.").foregroundStyle(.secondary) }
                    ForEach(s.devices) { d in
                        SettingRow(d.name, subtitle: d.lastUsed.map { "Last used " + Date(timeIntervalSince1970: $0).formatted(.relative(presentation: .named)) } ?? "Not used yet") {
                            Button("Remove", role: .destructive) { Task { await ra.remove(model, d.id) } }.buttonStyle(GlassButtonStyle())
                        }
                    }
                }
            }
            IPhoneRedeployGroup()
        }
        .task { await ra.refresh(model) }
    }
}
