import SwiftUI
import JarvisCore

/// The one consent dialog for every download: what it is, how big, its license, where it goes and where it comes from.
struct DownloadConsentSheet: View {
    @Environment(AppModel.self) private var model
    let item: DownloadItem
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                SettingsIconTile(symbol: "arrow.down.circle.fill", tint: .blue, size: 40)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Download \(item.title)?").font(.title3.bold())
                    Text(item.note).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }
            Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 8) {
                row("Size", "about " + ByteText.of(item.size))
                row("License", item.license)
                row("From", item.source)
                row("Stored in", item.storedAt)
            }
            .font(.callout)
            Text("This is the only thing ArjunOS sends over the network for this feature. After it's downloaded, everything runs on this Mac. You can delete it any time in Settings → Downloads.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if model.downloads.overview?.offline == true {
                SettingStatus(text: "Offline mode is on, so downloads are blocked. Turn it off in Settings → Privacy first.", kind: .warning)
            }
            HStack {
                Spacer()
                Button("Not now") { model.downloads.decline() }.keyboardShortcut(.cancelAction).buttonStyle(GlassButtonStyle())
                Button("Download") { Task { await model.downloads.confirm(item) } }
                    .keyboardShortcut(.defaultAction).buttonStyle(GlassButtonStyle(prominent: true))
                    .disabled(model.downloads.overview?.offline == true)
            }
        }
        .padding(24).frame(width: 480)
    }
    private func row(_ k: String, _ v: String) -> some View {
        GridRow { Text(k).foregroundStyle(.secondary); Text(v).textSelection(.enabled).lineLimit(2) }
    }
}

/// Progress, cancel and retry for one item. Used in Settings → Downloads and next to the feature that asked for it.
struct DownloadProgressRow: View {
    @Environment(AppModel.self) private var model
    let item: DownloadItem
    var body: some View {
        if let j = item.job {
            VStack(alignment: .leading, spacing: 6) {
                if j.active {
                    HStack(spacing: 10) {
                        if let f = j.fraction { ProgressView(value: f).tint(Theme.accent) } else { ProgressView().controlSize(.small) }
                        Button("Cancel") { Task { await model.downloads.cancel(item.id) } }.buttonStyle(GlassButtonStyle())
                    }
                    Text(progressText(j)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                } else if j.state == "failed" || j.state == "cancelled" {
                    HStack {
                        SettingStatus(text: j.state == "cancelled" ? "Cancelled. Downloading again continues where it stopped." : (j.error ?? "The download failed."), kind: .warning)
                        Spacer()
                        Button(j.state == "cancelled" ? "Resume" : "Retry") { Task { await model.downloads.confirm(item) } }.buttonStyle(GlassButtonStyle())
                    }
                }
            }
        }
    }
    private func progressText(_ j: DownloadJob) -> String {
        let done = ByteText.of(j.doneBytes)
        let total = j.totalBytes.map { " of " + ByteText.of($0) } ?? ""
        let what = j.state == "verifying" ? "Checking…" : (j.status.isEmpty ? "Downloading…" : j.status.prefix(1).uppercased() + j.status.dropFirst())
        return "\(what) \(done)\(total)"
    }
}

/// Settings → Downloads: everything ArjunOS can download, what is installed, and a delete button for each.
struct DownloadsSettingsPage: View {
    @Environment(AppModel.self) private var model
    @State private var confirmDelete: DownloadItem?
    var body: some View {
        let dl = model.downloads
        SettingsPageScaffold(.downloads) {
            if dl.overview?.offline == true { SettingStatus(text: "Offline mode is on: downloads are blocked.", kind: .warning) }
            if let e = dl.error { SettingStatus(text: e, kind: .warning) }
            let installed = dl.items.filter(\.installed), available = dl.items.filter { !$0.installed }
            SettingsGroup("Installed", footer: "Files are kept in \(dl.overview?.modelsDir ?? "the app's models folder"). Ollama models stay in Ollama's own store.") {
                if installed.isEmpty { SettingBlock { Text("Nothing downloaded yet.").foregroundStyle(.secondary) } }
                ForEach(installed) { it in
                    SettingRow(it.title, subtitle: "\(purpose(it.purpose)) · \(ByteText.of(it.size)) · \(it.license)") {
                        Button("Delete…", role: .destructive) { confirmDelete = it }.buttonStyle(GlassButtonStyle())
                    }
                }
            }
            SettingsGroup("Available", footer: "Nothing is downloaded until you click Download and agree. Sources are pinned: the Ollama library (through your local Ollama), Hugging Face and GitHub releases.") {
                ForEach(available) { it in
                    VStack(spacing: 0) {
                        SettingRow(it.title, subtitle: "\(purpose(it.purpose)) · about \(ByteText.of(it.size)) · \(it.license)") {
                            if it.job?.active != true {
                                Button("Download…") { Task { await dl.offer(it.id) } }.buttonStyle(GlassButtonStyle()).disabled(dl.overview?.offline == true)
                            }
                        }
                        if it.job != nil { SettingBlock { DownloadProgressRow(item: it) } }
                    }
                }
            }
        }
        .task { model.downloads.attach(model); await model.downloads.refresh(); if model.downloads.anyActive { model.downloads.startPolling() } }
        .confirmationDialog("Delete \(confirmDelete?.title ?? "")?", isPresented: Binding(get: { confirmDelete != nil }, set: { if !$0 { confirmDelete = nil } }), presenting: confirmDelete) { it in
            Button("Delete", role: .destructive) { Task { await model.downloads.delete(it.id) } }
        } message: { it in
            Text(it.kind == "ollama" ? "The model is removed from Ollama. Features that use it fall back or ask again." : "The files in \(it.storedAt) are removed. Features that use it fall back or ask again.")
        }
    }
    private func purpose(_ p: String) -> String {
        switch p {
        case "embeddings": "Semantic search"; case "vision": "Reading scanned pages"
        case "speech_input": "Voice input"; case "speech_output": "Spoken replies"
        default: p.capitalized
        }
    }
}
