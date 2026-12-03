import SwiftUI
import JarvisCore

// SPDX-License-Identifier: AGPL-3.0-only
// The "Personal" tab of the Knowledge screen: health report, progress, run / pause / resume, and a self-test.
// Everything shown comes from the local bridge (/v1/knowledge/*). Messages are written for people, each problem comes with a fix,
// and a failed request is shown as a sentence, never swallowed.

/// Knowledge: three tabs. "Obsidian" is the existing VaultView, unchanged. "Personal" is the knowledge base built from your own messages, notes and files.
/// "Graph" is that knowledge base as a 3D map you can explore.
struct KnowledgeTabs: View {
    private enum KTab: String, CaseIterable, Identifiable { case ask = "Ask", obsidian = "Obsidian", personal = "Personal", graph = "Graph"; var id: String { rawValue } }
    @State private var tab: KTab = .ask
    var body: some View {
        VStack(spacing: 0) {
            Picker("", selection: $tab) {
                ForEach(KTab.allCases) { t in Text(t.rawValue).tag(t) }
            }
            .pickerStyle(.segmented).labelsHidden().frame(maxWidth: 420).padding(.top, 10).padding(.bottom, 6)
            switch tab {
            case .ask: AskKnowledgeView()
            case .obsidian: VaultView()
            case .personal: PersonalKnowledgeView()
            case .graph: GraphScreen()
            }
        }
    }
}

// MARK: - Bridge payloads (the client decodes snake_case into camelCase)

private struct KDCheck: Decodable { let id: String; let title: String; let status: String; let message: String; let fix: String }
private struct KDReport: Decodable { let status: String; let headline: String; let checks: [KDCheck] }
private struct KDSourceCount: Decodable { let done: Int; let kept: Int }
private struct KDProgress: Decodable { let done: Int; let queued: Int; let survivors: Int; let junk: Int; let sensitive: Int; let failed: Int; let sources: [String: KDSourceCount] }
private struct KDLifetime: Decodable { let runs: Int; let read: Int; let kept: Int }
private struct KDStatus: Decodable { let enabled: Bool; let active: Bool; let running: Bool; let knowledgeNotes: Int; let progress: KDProgress; let lifetime: KDLifetime }
private struct KDSchedule: Decodable { let mode: String; let paused: Bool; let lastOutcome: String }
private struct KDAny: Decodable {}
private struct KDModelRow: Decodable { let endpoint: String; let id: String?; let local: Bool? }
private struct KDSettings: Decodable {
    let knowledgeEnabled: Bool?; let knowledgeConsented: Bool?; let knowledgeNotes: Bool?; let knowledgeWhatsapp: Bool?
    let knowledgeWhatsappChats: [String]?; let knowledgeModel: String?; let knowledgeSchedule: String?
}
private struct KDPatch: Encodable {                      // nil fields are left out of the request, so only what you change is sent
    var knowledgeEnabled: Bool?; var knowledgeConsented: Bool?; var knowledgeNotes: Bool?; var knowledgeWhatsapp: Bool?
    var knowledgeWhatsappChats: [String]?; var knowledgeModel: String?; var knowledgeSchedule: String?
}

// MARK: - View

struct PersonalKnowledgeView: View {
    @Environment(AppModel.self) private var model
    @State private var report: KDReport?
    @State private var selftest: KDReport?
    @State private var status: KDStatus?
    @State private var schedule: KDSchedule?
    @State private var settings: KDSettings?
    @State private var models: [KDModelRow] = []
    @State private var error: String?
    @State private var busy = false
    @State private var testing = false
    @State private var showActivity = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                header
                if let e = error { ErrorStrip(text: e) }
                setup
                controls
                progressBlock
                if let r = report { section("HEALTH", r) } else if error == nil { ProgressView().controlSize(.small) }
                if let t = selftest { section("SELF-TEST (SYNTHETIC DATA, NOTHING OF YOURS IS READ)", t) }
            }
            .padding(24).frame(maxWidth: 720, alignment: .leading)
        }
        .task {
            await refreshAll()
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                await refreshStatus()
            }
        }
    }

    // MARK: pieces

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            Label("Your personal knowledge base", systemImage: "brain.head.profile").font(.title2.weight(.semibold))
            Text("Short summaries of the messages, notes and files you choose, written on this Mac by a local model and kept as plain Markdown. Choose sources and a model in Setup below.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    private var setup: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("SETUP").font(.caption2.weight(.semibold)).foregroundStyle(.secondary).tracking(0.6)
            Toggle("Build my knowledge base", isOn: Binding(get: { settings?.knowledgeEnabled ?? false }, set: { v in Task { await save(KDPatch(knowledgeEnabled: v)) } }))
            Toggle("I understand: a local model on this Mac writes short summaries of the messages, notes and files I choose. Sensitive items are left out and nothing leaves this Mac.",
                   isOn: Binding(get: { settings?.knowledgeConsented ?? false }, set: { v in Task { await save(KDPatch(knowledgeConsented: v)) } }))
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            Toggle("Apple Notes (needs Full Disk Access; locked notes are never read)", isOn: Binding(get: { settings?.knowledgeNotes ?? false }, set: { v in Task { await save(KDPatch(knowledgeNotes: v)) } }))
            Toggle("WhatsApp, all chats (needs Full Disk Access)", isOn: Binding(get: { settings?.knowledgeWhatsapp ?? false },
                   set: { v in Task { await save(KDPatch(knowledgeWhatsapp: v, knowledgeWhatsappChats: v ? ["*"] : [])) } }))
            Picker("Model for summaries", selection: Binding(get: { settings?.knowledgeModel ?? "" }, set: { v in Task { await save(KDPatch(knowledgeModel: v)) } })) {
                Text("Choose a local model…").tag("")
                ForEach(localModels, id: \.self) { key in Text(String(key.split(separator: "|").last ?? "")).tag(key) }
            }
            Picker("Schedule", selection: Binding(get: { settings?.knowledgeSchedule ?? "off" }, set: { v in Task { await save(KDPatch(knowledgeSchedule: v)) } })) {
                Text("Only when I press Run").tag("off")
                Text("Nightly (about 3 am)").tag("nightly")
                Text("Every 24 hours").tag("interval")
            }
            Text("Everything here can be turned off at any time. Your original messages, notes and files are never changed or deleted.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Button { model.openSettings(.knowledgeSources) } label: {
                Label("Choose chats, folders and the schedule in Settings → Knowledge sources", systemImage: "gearshape")
            }.buttonStyle(.link).font(.callout)
        }
        .padding(12).background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private var localModels: [String] {
        models.compactMap { m -> String? in
            guard let id = m.id, m.local == true else { return nil }
            return "\(m.endpoint)|\(id)"
        }
    }

    private var controls: some View {
        HStack(spacing: 10) {
            if status?.running == true {
                Button { Task { await post("/v1/knowledge/cancel") } } label: { Label("Stop", systemImage: "stop.fill") }.buttonStyle(GlassButtonStyle(prominent: false))
            } else {
                Button { Task { await runNow() } } label: { Label("Run now", systemImage: "play.fill") }.buttonStyle(GlassButtonStyle(prominent: true)).disabled(busy)
            }
            if schedule?.paused == true {
                Button { Task { await post("/v1/knowledge/resume"); await refreshAll() } } label: { Label("Resume schedule", systemImage: "play.circle") }.buttonStyle(GlassButtonStyle(prominent: false))
            } else {
                Button { Task { await post("/v1/knowledge/pause"); await refreshAll() } } label: { Label("Pause", systemImage: "pause.circle") }.buttonStyle(GlassButtonStyle(prominent: false))
            }
            Button { Task { await refreshAll() } } label: { Label("Check again", systemImage: "arrow.clockwise") }.buttonStyle(GlassButtonStyle(prominent: false))
            Button { Task { await runSelfTest() } } label: { Label("Self-test", systemImage: "checkmark.shield") }.buttonStyle(GlassButtonStyle(prominent: false)).disabled(testing)
            if busy || testing { ProgressView().controlSize(.small) }
        }
    }

    @ViewBuilder private var progressBlock: some View {
        if let s = status {
            VStack(alignment: .leading, spacing: 6) {
                if s.running {
                    let total = max(s.progress.queued, s.progress.done, 1)
                    ProgressView(value: Double(s.progress.done), total: Double(total))
                    Text("Reading… \(s.progress.done) of \(s.progress.queued) so far. Kept \(s.progress.survivors), skipped \(s.progress.junk), left out \(s.progress.sensitive) as sensitive.")
                        .font(.callout).foregroundStyle(.secondary)
                    ForEach(s.progress.sources.keys.sorted(), id: \.self) { k in
                        if let c = s.progress.sources[k] { Text("• \(["imessage": "iMessage", "whatsapp": "WhatsApp", "file": "Files", "note": "Apple Notes", "photo": "Photos"][k] ?? k): \(c.done) read, \(c.kept) kept").font(.caption).foregroundStyle(.secondary) }
                    }
                } else {
                    Text("\(s.knowledgeNotes) notes in your knowledge base. Over time ArjunOS has read \(s.lifetime.read) items in \(s.lifetime.runs) runs and kept \(s.lifetime.kept).")
                        .font(.callout).foregroundStyle(.secondary)
                }
                if s.progress.sensitive > 0 || s.progress.failed > 0 {
                    Text("\(s.progress.sensitive) sensitive items were left out, and \(s.progress.failed) could not be read. Nothing sensitive is stored.")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Button { showActivity = true } label: { Label("See what was kept and skipped", systemImage: "list.bullet.rectangle") }
                    .buttonStyle(GlassButtonStyle(prominent: false)).padding(.top, 2)
            }
            .sheet(isPresented: $showActivity) { KnowledgeActivitySheet(client: model.bridge) }
        }
    }

    private func section(_ title: String, _ r: KDReport) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.caption2.weight(.semibold)).foregroundStyle(.secondary).tracking(0.6)
            Label(r.headline, systemImage: symbol(r.status)).font(.headline).foregroundStyle(color(r.status))
            ForEach(Array(r.checks.enumerated()), id: \.offset) { _, c in row(c) }
        }
    }

    private func row(_ c: KDCheck) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol(c.status)).foregroundStyle(color(c.status)).frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                Text(c.title).font(.callout.weight(.medium))
                Text(c.message).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                if !c.fix.isEmpty {
                    Text("What to do: \(c.fix)").font(.callout).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(10).background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    private func symbol(_ s: String) -> String {
        switch s {
        case "ok": return "checkmark.circle.fill"
        case "warn": return "exclamationmark.triangle.fill"
        case "fail": return "xmark.octagon.fill"
        default: return "info.circle.fill"
        }
    }

    private func color(_ s: String) -> Color {
        switch s {
        case "ok": return .green
        case "warn": return .orange
        case "fail": return .red
        default: return .secondary
        }
    }

    // MARK: bridge calls (every failure becomes a sentence on screen)

    private func friendly(_ e: Error) -> String {
        if let b = e as? BridgeError {
            switch b {
            case .http(_, let m): return m
            case .transport, .notRunning: return "The local bridge isn't running. Open Settings → Diagnostics to restart it."
            case .timedOut: return b.localizedDescription
            case .decoding(let m): return "The bridge answered in a way this version of the app does not understand (\(m)). Update both the app and the bridge from the same package."
            }
        }
        return e.localizedDescription
    }

    private func refreshAll() async {
        guard let c = model.bridge else { error = "The local bridge isn't running. Open Settings → Diagnostics to restart it."; return }
        do {
            report = try await c.get("/v1/knowledge/diagnostics", as: KDReport.self)
            status = try await c.get("/v1/knowledge/status", as: KDStatus.self)
            schedule = try await c.get("/v1/knowledge/schedule", as: KDSchedule.self)
            settings = try await c.get("/v1/settings", as: KDSettings.self)
            if let rows = try? await c.get("/v1/models", as: [KDModelRow].self) { models = rows }      // no running model server is not an error here
            error = nil
        } catch { self.error = friendly(error) }
    }

    private func refreshStatus() async {
        guard let c = model.bridge else { return }
        do {
            let was = status?.running ?? false
            status = try await c.get("/v1/knowledge/status", as: KDStatus.self)
            if was && status?.running == false { await refreshAll() }          // a run just ended: refresh the health report too
        } catch { /* a missed poll is not worth a message; the next one or the next action reports it */ }
    }

    private func save(_ patch: KDPatch) async {
        guard let c = model.bridge else { error = "The local bridge isn't running. Open Settings → Diagnostics to restart it."; return }
        do { let _: KDAny = try await c.send("PUT", "/v1/settings", body: patch); error = nil } catch { self.error = friendly(error) }
        await refreshAll()
    }

    private func post(_ path: String) async {
        guard let c = model.bridge else { error = "The local bridge isn't running. Open Settings → Diagnostics to restart it."; return }
        do { let _: KDAny = try await c.send("POST", path); error = nil } catch { self.error = friendly(error) }
        await refreshStatus()
    }

    private func runNow() async {
        guard let c = model.bridge else { error = "The local bridge isn't running. Open Settings → Diagnostics to restart it."; return }
        busy = true; defer { busy = false }
        if let k = try? await c.knowledgeSettings(), k.knowledgePhotos == true {         // photos come from PhotoKit, so the app exports them first
            if let problem = await PhotosExport.run(days: k.knowledgePhotosDays ?? 730) { self.error = problem }
        }
        do { let _: KDAny = try await c.send("POST", "/v1/knowledge/run", body: ["mode": "auto"]); if PhotosExport.lastProblem == nil { error = nil } } catch { self.error = friendly(error) }
        await refreshStatus()
    }

    private func runSelfTest() async {
        guard let c = model.bridge else { error = "The local bridge isn't running. Open Settings → Diagnostics to restart it."; return }
        testing = true; defer { testing = false }
        do { selftest = try await c.send("POST", "/v1/knowledge/selftest", as: KDReport.self); error = nil } catch { self.error = friendly(error) }
    }
}
