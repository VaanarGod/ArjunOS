// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import JarvisCore

/// Home: is the Mac reachable, which model and agent are active, what's connected on the Mac, what's running, recent chats.
/// It refreshes every 20 seconds only while it's on screen and the Mac is connected.
struct DashboardView: View {
    @Environment(PhoneModel.self) private var model
    @Environment(VoiceController.self) private var voice
    @Binding var tab: RootView.Tab
    @Binding var openChat: UUID?
    @State private var showModels = false
    @State private var showTailscale = false
    @State private var appeared = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 14) {
                    hero.modifier(Rise(i: 0, on: appeared))
                    modelCard.modifier(Rise(i: 1, on: appeared))
                    servicesCard.modifier(Rise(i: 2, on: appeared))
                    networkCard.modifier(Rise(i: 3, on: appeared))
                    if model.status?.shareActivity == true { activityCard.modifier(Rise(i: 4, on: appeared)) }
                    recentCard.modifier(Rise(i: 5, on: appeared))
                }
                .padding(16)
            }
            .background(PhoneTheme.window.ignoresSafeArea())
            .navigationTitle("ArjunOS")
            .refreshable { await model.connect() }
            .task {
                withAnimation(PhoneTheme.spring) { appeared = true }
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(20))
                    if model.link.isOnline { await model.refreshAll() }
                }
            }
            .sheet(isPresented: $showModels) { ModelPicker().presentationDetents([.medium, .large]) }
            .sheet(isPresented: $showTailscale) { TailscaleHelpView() }
        }
    }

    // MARK: cards
    private var hero: some View {
        HStack(spacing: 16) {
            VoiceOrb(phase: .idle, level: 0, size: 70)
                .onTapGesture { tab = .voice }
                .accessibilityLabel("Open voice")
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    StatusDot(kind: model.link.dot, pulsing: model.link == .connecting)
                    Text(model.link.title).font(.subheadline.weight(.semibold)).foregroundStyle(PhoneTheme.text)
                }
                Text(subtitle).font(.footnote).foregroundStyle(PhoneTheme.muted).lineLimit(2)
                if case .offline = model.link {
                    HStack {
                        Button("Retry now") { Task { await model.connect() } }.buttonStyle(.borderedProminent).controlSize(.small)
                        Button("Help") { showTailscale = true }.buttonStyle(.bordered).controlSize(.small)
                    }
                }
            }
            Spacer(minLength: 0)
        }
        .padding(16)
        .background(LinearGradient(colors: [PhoneTheme.surface, PhoneTheme.hex(0x18233a)], startPoint: .topLeading, endPoint: .bottomTrailing),
                    in: RoundedRectangle(cornerRadius: 22, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 22, style: .continuous).strokeBorder(PhoneTheme.hairline))
    }

    private var subtitle: String {
        switch model.link {
        case .online:
            let mac = model.status?.mac ?? "your Mac"
            return "\(mac) · ArjunOS \(model.status?.version ?? "")" + (model.status?.offline == true ? " · offline mode" : "")
        case .offline(let m): return model.retryIn.map { "Trying again in \($0) s. " } .map { $0 + m } ?? m
        case .connecting: return "Reaching \(model.pairing?.host ?? "your Mac")…"
        case .unauthorized: return "The Mac no longer accepts this iPhone. Pair it again in Settings."
        case .idle: return "Not paired."
        }
    }

    private var modelCard: some View {
        Card(title: "Assistant", symbol: "cpu") {
            Button { showModels = true } label: {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(model.activeModel?.id ?? "No model chosen").font(.headline).foregroundStyle(PhoneTheme.text)
                        Text(model.activeModel.map { $0.local ? "Local on your Mac · \($0.endpoint)" : "Cloud · \($0.endpoint)" } ?? "\(model.models.count) models available")
                            .font(.caption).foregroundStyle(PhoneTheme.muted)
                    }
                    Spacer()
                    StatusDot(kind: model.activeModel == nil ? .warn : (model.link.isOnline ? .good : .off))
                    Image(systemName: "chevron.right").font(.caption).foregroundStyle(PhoneTheme.muted)
                }
            }
            if let a = model.activeAgent {
                HStack {
                    Image(systemName: a.icon).foregroundStyle(PhoneTheme.accentSoft)
                    Text("Agent: \(a.name)").font(.subheadline).foregroundStyle(PhoneTheme.text)
                    Spacer()
                    Button("Clear") { model.agentID = nil }.font(.caption)
                }
            }
            HStack(spacing: 10) {
                quick("New chat", "square.and.pencil") { model.newConversation(); openChat = model.current.id; tab = .chats }
                quick("Talk", "waveform") { tab = .voice }
            }
        }
    }

    private func quick(_ t: String, _ s: String, _ act: @escaping () -> Void) -> some View {
        Button(action: act) {
            Label(t, systemImage: s).font(.subheadline.weight(.semibold)).frame(maxWidth: .infinity).padding(.vertical, 10)
                .background(PhoneTheme.raised, in: RoundedRectangle(cornerRadius: 12)).foregroundStyle(PhoneTheme.text)
        }
    }

    private var servicesCard: some View {
        Card(title: "On your Mac", symbol: "desktopcomputer") {
            if let s = model.status {
                LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], alignment: .leading, spacing: 10) {
                    ForEach(s.services) { svc in
                        HStack(spacing: 8) { StatusDot(kind: svc.on ? .good : .off); Text(svc.title).font(.footnote).foregroundStyle(svc.on ? PhoneTheme.text : PhoneTheme.muted) }
                    }
                    HStack(spacing: 8) { StatusDot(kind: .good); Text("Voice: " + voiceText(s)).font(.footnote).foregroundStyle(PhoneTheme.text) }
                }
            } else {
                Text(model.link.isOnline ? "This Mac's ArjunOS is older and doesn't share its status. Update it to see services." : "Connect to see what's running on your Mac.")
                    .font(.footnote).foregroundStyle(PhoneTheme.muted)
            }
        }
    }

    private func voiceText(_ s: CompanionStatusInfo) -> String {
        let stt = s.voice.stt.map { $0 == "apple" ? "iPhone" : $0.capitalized } ?? "iPhone"
        return stt + (s.voice.tts == "piper" ? " + Piper" : "")
    }

    private var networkCard: some View {
        Card(title: "Connection", symbol: "point.3.connected.trianglepath.dotted") {
            Button { showTailscale = true } label: {
                VStack(alignment: .leading, spacing: 8) {
                    row("This iPhone", model.network.summary, model.network.satisfied ? .good : .bad)
                    row("Tailscale on iPhone", model.network.tailscaleAddress ?? (model.network.vpnActive ? "VPN on, no Tailscale address" : "Off"),
                        model.network.tailscaleAddress != nil ? .good : (model.pairedOverTailscale ? .bad : .off))
                    if let ts = model.status?.tailscale, ts.installed == true {
                        row("Tailscale on Mac", ts.state == "connected" ? (ts.ips?.first ?? "Connected") : (ts.detail ?? ts.state ?? "Unknown"), ts.state == "connected" ? .good : .warn)
                    }
                    row("Paired address", model.pairing.map { "\($0.host):\($0.port)" + (model.pairedOverTailscale ? " (Tailscale)" : " (Wi-Fi)") } ?? "–", model.link.isOnline ? .good : .off)
                    if let seen = model.lastSeen { Text("Last answer \(seen.formatted(.relative(presentation: .named)))").font(.caption2).foregroundStyle(PhoneTheme.muted) }
                }
            }
            .buttonStyle(.plain)
        }
    }

    private func row(_ k: String, _ v: String, _ kind: StatusDot.Kind) -> some View {
        HStack(spacing: 8) {
            StatusDot(kind: kind)
            Text(k).font(.footnote).foregroundStyle(PhoneTheme.muted)
            Spacer()
            Text(v).font(.footnote.monospacedDigit()).foregroundStyle(PhoneTheme.text).lineLimit(1).truncationMode(.middle)
        }
    }

    private var activityCard: some View {
        Card(title: "Activity", symbol: "bolt.horizontal.circle") {
            let a = model.activity
            if let a, a.runningCount > 0 || !a.tasks.isEmpty || !a.crews.isEmpty {
                ForEach(a.crews.filter(\.running)) { c in activityRow("person.3.sequence", "Crew running", c.id, running: true) }
                ForEach(a.tasks.prefix(5)) { t in activityRow("gearshape.2", t.agent, t.state.capitalized + (t.model.map { " · " + ($0.split(separator: "|").last.map(String.init) ?? $0) } ?? ""), running: t.state == "running") }
            } else {
                Text("Nothing running on the Mac right now.").font(.footnote).foregroundStyle(PhoneTheme.muted)
            }
            if let routines = a?.routines.filter({ $0.enabled != false }), !routines.isEmpty {
                Divider().overlay(PhoneTheme.hairline)
                ForEach(routines.prefix(4), id: \.id) { r in
                    activityRow(r.kind == "brief" ? "sun.max" : "bell", r.title ?? "Routine",
                                r.nextRun.map { "Next " + Date(timeIntervalSince1970: $0).formatted(.relative(presentation: .named)) } ?? "Scheduled", running: false)
                }
            }
            if !model.agents.isEmpty {
                Divider().overlay(PhoneTheme.hairline)
                Text("Agents").font(.caption.weight(.semibold)).foregroundStyle(PhoneTheme.muted)
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(model.agents) { ag in
                            Button {
                                model.agentID = model.agentID == ag.id ? nil : ag.id
                                UISelectionFeedbackGenerator().selectionChanged()
                            } label: {
                                Label(ag.name, systemImage: ag.icon).font(.footnote.weight(.medium)).padding(.horizontal, 10).padding(.vertical, 7)
                                    .background(model.agentID == ag.id ? PhoneTheme.accent.opacity(0.35) : PhoneTheme.raised, in: Capsule())
                                    .foregroundStyle(PhoneTheme.text)
                            }
                        }
                    }
                }
                Text("Agents answer with their own instructions. Their tools stay on the Mac.").font(.caption2).foregroundStyle(PhoneTheme.muted)
            }
        }
    }

    private func activityRow(_ s: String, _ t: String, _ d: String, running: Bool) -> some View {
        HStack(spacing: 10) {
            Image(systemName: s).foregroundStyle(running ? PhoneTheme.accentSoft : PhoneTheme.muted).frame(width: 20)
                .symbolEffect(.pulse, isActive: running)
            VStack(alignment: .leading, spacing: 1) { Text(t).font(.subheadline).foregroundStyle(PhoneTheme.text).lineLimit(1); Text(d).font(.caption).foregroundStyle(PhoneTheme.muted).lineLimit(1) }
            Spacer()
        }
    }

    private var recentCard: some View {
        Card(title: "Recent chats", symbol: "bubble.left.and.bubble.right") {
            if model.conversations.isEmpty { Text("No chats yet.").font(.footnote).foregroundStyle(PhoneTheme.muted) }
            ForEach(model.conversations.prefix(4)) { c in
                Button { model.open(c); openChat = c.id; tab = .chats } label: {
                    HStack {
                        Text(c.title).font(.subheadline).foregroundStyle(PhoneTheme.text).lineLimit(1)
                        Spacer()
                        Text(c.updatedAt.formatted(.relative(presentation: .named))).font(.caption2).foregroundStyle(PhoneTheme.muted)
                    }
                }
            }
            if model.conversations.count > 4 { Button("All chats") { tab = .chats }.font(.footnote) }
        }
    }
}

/// Cards rise in one after another the first time the dashboard opens.
private struct Rise: ViewModifier {
    var i: Int; var on: Bool
    func body(content: Content) -> some View {
        content.opacity(on ? 1 : 0).offset(y: on ? 0 : 18)
            .animation(PhoneTheme.spring.delay(Double(i) * 0.05), value: on)
    }
}

/// Models and agents, grouped like the Mac's model menu.
struct ModelPicker: View {
    @Environment(PhoneModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    var body: some View {
        NavigationStack {
            List {
                let local = model.models.filter(\.local), cloud = model.models.filter { !$0.local }
                if !local.isEmpty { Section("On your Mac") { ForEach(local) { row($0) } } }
                if !cloud.isEmpty { Section("Cloud (your keys)") { ForEach(cloud) { row($0) } } }
                if model.models.isEmpty { Text(model.link.isOnline ? "No models. Is Ollama or LM Studio running on the Mac?" : "Connect to your Mac to see its models.").foregroundStyle(.secondary) }
                if !model.agents.isEmpty {
                    Section {
                        Button { model.agentID = nil } label: { check("No agent (plain assistant)", model.agentID == nil) }
                        ForEach(model.agents) { a in
                            Button { model.agentID = a.id } label: { check(a.name, model.agentID == a.id, a.description) }
                        }
                    } header: { Text("Agent") } footer: { Text("An agent answers with its own instructions. Its tools only run on the Mac.") }
                }
            }
            .navigationTitle("Model").navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Done") { dismiss() } }
            .refreshable { await model.refreshAll() }
        }
    }
    private func row(_ m: CompanionModel) -> some View {
        Button { model.modelRef = m.ref; UISelectionFeedbackGenerator().selectionChanged() } label: { check(m.id, model.modelRef == m.ref, m.endpoint) }
    }
    private func check(_ t: String, _ on: Bool, _ sub: String = "") -> some View {
        HStack {
            VStack(alignment: .leading) { Text(t).foregroundStyle(.primary); if !sub.isEmpty { Text(sub).font(.caption).foregroundStyle(.secondary).lineLimit(2) } }
            Spacer()
            if on { Image(systemName: "checkmark").foregroundStyle(PhoneTheme.accent) }
        }
    }
}
