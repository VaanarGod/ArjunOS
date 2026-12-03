import SwiftUI
import AppKit
import JarvisCore

/// One page for everything that plugs into the assistant: suggested connectors for the apps used most,
/// MCP servers (the former "MCP Servers" page), plugins (the marketplace) and skills.
enum ConnectorsTab: String, CaseIterable, Identifiable {
    case suggested = "Suggested", mcp = "MCP servers", plugins = "Plugins", skills = "Skills"
    var id: String { rawValue }
    var symbol: String {
        switch self { case .suggested: "sparkles"; case .mcp: "server.rack"; case .plugins: "puzzlepiece.extension"; case .skills: "wand.and.rays" }
    }
}

struct ConnectorsScreen: View {
    @SceneStorage("connectorsTab") private var tab: ConnectorsTab = .suggested

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Connectors").font(.largeTitle.bold())
                Spacer()
                Picker("", selection: $tab) { ForEach(ConnectorsTab.allCases) { t in Label(t.rawValue, systemImage: t.symbol).tag(t) } }
                    .pickerStyle(.segmented).labelsHidden().frame(maxWidth: 520)
            }
            .padding(.horizontal, 28)
            Group {
                switch tab {
                case .suggested: SuggestedConnectorsTab { tab = .mcp }
                case .mcp: McpView(embedded: true)
                case .plugins: MarketplaceTab()
                case .skills: SkillsConnectorTab()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .padding(.top, 8)
    }
}

// MARK: - Suggested

private struct SuggestedConnectorsTab: View {
    @Environment(AppModel.self) private var model
    let showServers: () -> Void
    @AppStorage(AppUsageTracker.enabledKey) private var tracking = true
    @AppStorage("connectorsDismissed") private var dismissedRaw = ""
    @State private var usage: [AppUsageTracker.Usage] = []
    @State private var loaded = false
    @State private var adding: EditTarget?

    private struct Row: Identifiable { let s: ConnectorSuggestion; let appID: String; let minutes: Double?; var id: String { s.id } }

    private var dismissed: Set<String> { Set(dismissedRaw.split(separator: ",").map(String.init)) }

    /// Top apps by daily use that have a connector, then other installed apps that have one.
    private var rows: (used: [Row], installed: [Row]) {
        var seen = Set<String>(), used: [Row] = [], installed: [Row] = []
        for u in usage where u.minutesPerDay >= 1 {
            guard let s = ConnectorCatalog.suggestion(for: u.id), !seen.contains(s.id), !dismissed.contains(s.id) else { continue }
            seen.insert(s.id); used.append(Row(s: s, appID: u.id, minutes: u.minutesPerDay))
            if used.count == 8 { break }
        }
        for s in ConnectorCatalog.all where !seen.contains(s.id) && !dismissed.contains(s.id) {
            if let id = s.apps.first(where: { NSWorkspace.shared.urlForApplication(withBundleIdentifier: $0) != nil }) {
                installed.append(Row(s: s, appID: id, minutes: nil))
            }
        }
        return (used, installed)
    }

    var body: some View {
        let r = rows
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Connectors for the apps you use most each day. Nothing is added until you press Add, and every MCP server still needs your approval before it runs. Which apps you use is worked out on this Mac and never leaves it.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)

                SettingsGroup("For your most-used apps", footer: usageFooter) {
                    if !loaded {
                        SettingBlock { ProgressView().controlSize(.small) }
                    } else if r.used.isEmpty {
                        SettingBlock {
                            Text(tracking ? "No suggestions yet. They appear as \(AppName.current) sees which apps you use; give it a day."
                                          : "Learning from app use is off. Switch it on below to get suggestions for the apps you use most.")
                                .font(.callout).foregroundStyle(.secondary)
                        }
                    }
                    ForEach(r.used) { row in card(row) }
                }

                if !r.installed.isEmpty {
                    SettingsGroup("Also on this Mac") { ForEach(r.installed) { row in card(row) } }
                }

                SettingsGroup("Privacy") {
                    SettingToggleRow(title: "Learn which apps I use",
                                     subtitle: "Counts minutes per app while it's in front, kept for 14 days in Application Support. Screen Time history is also read if macOS already allows it.",
                                     isOn: Binding(get: { tracking }, set: { v in
                                         tracking = v
                                         if v { AppUsageTracker.shared.start() } else { AppUsageTracker.shared.stop() }
                                         Task { await reload() }
                                     }))
                    SettingBlock {
                        HStack(spacing: 14) {
                            Button("Forget app use") { AppUsageTracker.shared.clear(); Task { await reload() } }.buttonStyle(.link)
                            if !dismissed.isEmpty { Button("Show hidden suggestions") { dismissedRaw = "" }.buttonStyle(.link) }
                        }
                    }
                }
            }
            .padding(.horizontal, 28).padding(.bottom, 24).frame(maxWidth: 860, alignment: .leading).frame(maxWidth: .infinity)
        }
        .task { await reload() }
        .sheet(item: $adding) { t in ServerEditor(target: t) { adding = nil; Task { await model.refreshMCP() } } }
    }

    private var usageFooter: String? {
        guard loaded, let top = usage.first else { return nil }
        return "Most used lately: " + usage.prefix(3).map { "\(appName($0.id)) (\(minutes($0.minutesPerDay)))" }.joined(separator: ", ") + (top.minutesPerDay > 0 ? "." : "")
    }

    private func reload() async {
        usage = tracking ? await AppUsageTracker.shared.ranking() : []
        if model.mcpServers.isEmpty { await model.refreshMCP() }
        loaded = true
    }

    @ViewBuilder private func card(_ row: Row) -> some View {
        let s = row.s
        SettingBlock {
            HStack(alignment: .top, spacing: 12) {
                appIcon(row.appID)
                VStack(alignment: .leading, spacing: 4) {
                    HStack(spacing: 6) {
                        Text(s.title).font(.headline)
                        if let m = row.minutes { Text("\(appName(row.appID)) · \(minutes(m)) a day").font(.caption).foregroundStyle(.secondary) }
                        else { Text(appName(row.appID)).font(.caption).foregroundStyle(.secondary) }
                    }
                    Text(s.summary).font(.callout).fixedSize(horizontal: false, vertical: true)
                    if let n = s.needs { Text("Needs: \(n)").font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
                    if let src = s.source { Text("By \(src)").font(.caption2).foregroundStyle(.tertiary) }
                }
                Spacer(minLength: 12)
                VStack(alignment: .trailing, spacing: 6) {
                    action(s)
                    Button("Hide") { dismissedRaw = (dismissed.union([s.id])).sorted().joined(separator: ",") }
                        .buttonStyle(.link).font(.caption)
                }
            }
        }
    }

    @ViewBuilder private func action(_ s: ConnectorSuggestion) -> some View {
        switch s.kind {
        case .mcp(let name, let json):
            if model.mcpServers.contains(where: { $0.name == name }) {
                Button { showServers() } label: { Label("Added", systemImage: "checkmark") }.buttonStyle(GlassButtonStyle())
            } else {
                Button("Add…") { adding = EditTarget(name: name, text: json, isNew: true) }.buttonStyle(.borderedProminent)
            }
        case .builtIn(let b):
            Button("Open") {
                switch b {
                case .appleApps: model.openSettings(.files)
                case .mail: model.show(.mail)
                case .knowledge: model.openSettings(.knowledge)
                }
            }.buttonStyle(GlassButtonStyle())
        }
    }

    private func appIcon(_ id: String) -> some View {
        Group {
            if let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: id) {
                Image(nsImage: NSWorkspace.shared.icon(forFile: url.path)).resizable()
            } else {
                Image(systemName: "app.dashed").resizable().foregroundStyle(.secondary)
            }
        }
        .frame(width: 32, height: 32)
    }

    private func appName(_ id: String) -> String {
        guard let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: id) else { return id }
        return FileManager.default.displayName(atPath: url.path).replacingOccurrences(of: ".app", with: "")
    }

    private func minutes(_ m: Double) -> String { m >= 60 ? String(format: "%.1f h", m / 60) : "\(Int(m.rounded())) min" }
}

// MARK: - Skills

private struct SkillsConnectorTab: View {
    @Environment(AppModel.self) private var model
    @State private var learning = LearningModel()
    @State private var open: SkillRecord?
    @State private var adding = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Skills are short procedures that worked before. \(AppName.current) learns them from your chats, you can write your own, and plugins can bring more as drafts.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if let s = learning.status {
                    SettingsGroup {
                        SettingToggleRow(title: "Use saved skills in answers", subtitle: "A skill that matches your request is shown to the model as a reference.",
                                         isOn: Binding(get: { s.useSkills }, set: { v in Task { await learning.update(model, .init(useSkills: v)) } }))
                    }
                    SettingsGroup("Skill library") {
                        if learning.skills.isEmpty {
                            SettingBlock { Text("No skills yet.").font(.callout).foregroundStyle(.secondary) }
                        }
                        ForEach(learning.skills) { sk in
                            SettingRow(sk.description.isEmpty ? sk.name : sk.description,
                                       subtitle: (sk.source == "user" ? "Added by you" : "Learned") + " · used \(sk.uses)× · " + (sk.status == "published" ? "Published" : sk.status == "disabled" ? "Off" : "Draft")) {
                                Button("Open") { open = sk }.buttonStyle(GlassButtonStyle())
                            }
                        }
                        SettingBlock {
                            HStack(spacing: 14) {
                                Button { adding = true } label: { Label("New skill…", systemImage: "plus") }.buttonStyle(.link)
                                Button("Learning settings…") { model.openSettings(.learning) }.buttonStyle(.link)
                            }
                        }
                    }
                } else if let e = learning.error {
                    SettingStatus(text: e, kind: .bad)
                } else { ProgressView().controlSize(.small) }
            }
            .padding(.horizontal, 28).padding(.bottom, 24).frame(maxWidth: 860, alignment: .leading).frame(maxWidth: .infinity)
        }
        .task { await learning.refresh(model) }
        .sheet(item: $open) { sk in SkillEditorSheet(skill: sk, learning: learning) }
        .sheet(isPresented: $adding) { NewSkillSheet(learning: learning) }
    }
}
