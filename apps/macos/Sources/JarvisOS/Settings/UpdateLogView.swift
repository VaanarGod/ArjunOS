import SwiftUI
import JarvisCore

/// Settings → About → Update log: what changed in this version, and every earlier one in a sheet (from CHANGELOG.md in the app).
struct UpdateLogGroup: View {
    @State private var releases: [Changelog.Release] = []
    @State private var showAll = false

    var body: some View {
        SettingsGroup("Update log") {
            if let r = releases.first(where: { $0.version == AppVersion.running }) ?? releases.first(where: { $0.version != "Unreleased" }) {
                SettingBlock {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("What's new in \(r.version)\(r.date.map { " · \($0)" } ?? "")").font(.headline)
                        RichText(key: "changelog-\(r.version)", markdown: r.notes)
                    }
                }
            } else {
                SettingBlock { Text("The update log isn't included in this build.").font(.callout).foregroundStyle(.secondary) }
            }
            if releases.count > 1 {
                SettingRow("Earlier versions") { Button("Show all") { showAll = true }.buttonStyle(GlassButtonStyle()) }
            }
        }
        .task { if releases.isEmpty { releases = Changelog.load() } }
        .sheet(isPresented: $showAll) {
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    Text("Update log").font(.title2.bold()); Spacer()
                    Button("Done") { showAll = false }.buttonStyle(GlassButtonStyle()).keyboardShortcut(.defaultAction)
                }.padding(20)
                Divider()
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 18) {
                        ForEach(releases.filter { $0.version != "Unreleased" }) { r in
                            VStack(alignment: .leading, spacing: 6) {
                                Text("\(r.version)\(r.date.map { " · \($0)" } ?? "")").font(.headline)
                                RichText(key: "changelog-all-\(r.version)", markdown: r.notes)
                            }
                        }
                    }.padding(20)
                }
            }
            .frame(width: 620, height: 640)
        }
    }
}
