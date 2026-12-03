// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import JarvisCore
import SwiftUI

/// Work → Meetings: the calls you transcribed, each with its notes and transcript. Everything is on this Mac.
struct MeetingsTab: View {
    @Environment(AppModel.self) private var model
    @AppStorage(MeetingController.watchKey) private var watch = false
    @AppStorage(MeetingController.modelKey) private var notesModel = ""
    @State private var open: Meeting?
    @State private var title = ""
    @State private var showTranscript = false

    private var mc: MeetingController { model.meetings }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            controls
            if let e = mc.error { SettingStatus(text: e, kind: .bad) }
            HStack(alignment: .top, spacing: 14) {
                list.frame(width: 280)
                detail.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            }
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .task { await mc.refresh(); if let id = mc.selected { await load(id) } }
        .task(id: mc.list.contains(where: \.isWorking)) {              // follow a meeting that is still being written, only while this page is open
            while !Task.isCancelled, mc.list.contains(where: \.isWorking) {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                await mc.refresh()
                if let id = open?.id { await load(id) }
            }
        }
        .onChange(of: mc.selected) { _, id in if let id { Task { await load(id) } } }
    }

    private var controls: some View {
        WorkspaceCard {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 12) {
                    Toggle("Notice calls", isOn: Binding(get: { watch }, set: { watch = $0; mc.setWatching($0) })).toggleStyle(.switch)
                    Text("When Zoom, Teams, Google Meet or another call app uses the mic, ArjunOS asks whether to transcribe it.")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    if case .recording = mc.phase {
                        Button("Stop recording") { Task { await mc.stop() } }.buttonStyle(GlassButtonStyle(prominent: true))
                    } else {
                        Button("Record a meeting now") { Task { await mc.start(app: "Meeting") } }.buttonStyle(GlassButtonStyle())
                    }
                }
                HStack(spacing: 8) {
                    Picker("Notes written by", selection: $notesModel) {
                        Text("Chat's model when it's local").tag("")
                        ForEach(mc.localModels) { m in Text(m.modelID ?? m.id).tag(m.id) }
                    }.frame(maxWidth: 420)
                    if mc.localModels.isEmpty { Text("No local model found. Install one in Models.").font(.caption).foregroundStyle(.orange) }
                    Spacer()
                    Text("Transcripts use your Whisper setup in Settings → Voice. Recordings are deleted once transcribed.").font(.caption).foregroundStyle(.tertiary)
                }
            }
        }
    }

    private var list: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 6) {
                if mc.list.isEmpty {
                    Text("No meetings yet. Turn on Notice calls, or press Record a meeting now.").foregroundStyle(.secondary).padding(.top, 8)
                }
                ForEach(mc.list) { m in
                    Button { mc.selected = m.id; Task { await load(m.id) } } label: {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(m.title).font(.headline).lineLimit(1)
                            HStack(spacing: 6) {
                                Text(m.startedDate, format: .dateTime.month().day().hour().minute())
                                Text("·"); Text(m.app)
                                if m.isWorking { ProgressView().controlSize(.mini) }
                                Text(m.statusLabel).foregroundStyle(m.status == "failed" ? .orange : .secondary)
                            }.font(.caption).foregroundStyle(.secondary)
                        }
                        .padding(10).frame(maxWidth: .infinity, alignment: .leading)
                        .background(open?.id == m.id ? Color.accentColor.opacity(0.15) : .clear, in: RoundedRectangle(cornerRadius: 10))
                        .contentShape(Rectangle())
                    }.buttonStyle(.plain)
                }
            }
        }
    }

    @ViewBuilder private var detail: some View {
        if let m = open {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        TextField("Title", text: $title).textFieldStyle(.plain).font(.title2.bold())
                            .onSubmit { Task { await mc.rename(m.id, title); await load(m.id) } }
                        Spacer()
                        Button { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(exportText(m), forType: .string) } label: { Label("Copy", systemImage: "doc.on.doc") }
                            .buttonStyle(GlassButtonStyle()).disabled(m.summary?.isEmpty ?? true)
                        Button(role: .destructive) { confirmDelete(m) } label: { Label("Delete", systemImage: "trash") }.buttonStyle(GlassButtonStyle())
                    }
                    Text("\(m.app) · \(m.startedDate.formatted(date: .abbreviated, time: .shortened))\(m.duration.map { " · " + Meeting.length($0) } ?? "")")
                        .font(.callout).foregroundStyle(.secondary)
                    if m.isWorking { HStack { ProgressView().controlSize(.small); Text(m.statusLabel) }.foregroundStyle(.secondary) }
                    if let e = m.error {
                        SettingStatus(text: e, kind: m.status == "failed" ? .bad : .warning)
                        if m.status == "failed" { Button("Try again") { Task { await mc.retry(m.id); await load(m.id) } }.buttonStyle(GlassButtonStyle(prominent: true)) }
                    }
                    if let s = m.summary, !s.isEmpty { RichText(key: "meeting-\(m.id)-\(s.count)", markdown: s) }
                    if m.status == "done", let s = m.summary, !s.isEmpty { MeetingFollowUpsCard(meetingID: m.id, meetingTitle: m.title, notesKey: s.hashValue) }
                    if let t = m.transcript, !t.isEmpty {
                        DisclosureGroup("Transcript (\(t.count) lines)", isExpanded: $showTranscript) {
                            LazyVStack(alignment: .leading, spacing: 6) {
                                ForEach(Array(t.enumerated()), id: \.offset) { _, s in
                                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                                        Text(MeetingCard.clock(s.start)).font(.caption.monospacedDigit()).foregroundStyle(.tertiary).frame(width: 44, alignment: .trailing)
                                        Text(s.speaker).font(.caption.bold()).foregroundStyle(s.speaker == "You" ? Color.accentColor : .secondary).frame(width: 52, alignment: .leading)
                                        Text(s.text).textSelection(.enabled)
                                    }
                                }
                            }.padding(.top, 6)
                        }
                    }
                }.padding(.trailing, 8)
            }
        } else {
            Text(mc.list.isEmpty ? "" : "Pick a meeting to see its notes.").foregroundStyle(.secondary)
        }
    }

    private func load(_ id: String) async {
        guard let m = await mc.detail(id) else { open = nil; return }
        if open?.id != m.id { title = m.title; showTranscript = false } else if open?.title != m.title { title = m.title }
        open = m
    }

    private func exportText(_ m: Meeting) -> String {
        "# \(m.title)\n\n\(m.summary ?? "")\n\n## Transcript\n\n" + (m.transcript ?? []).map { "[\(MeetingCard.clock($0.start))] \($0.speaker): \($0.text)" }.joined(separator: "\n")
    }

    private func confirmDelete(_ m: Meeting) {
        let a = NSAlert(); a.messageText = "Delete \u{201C}\(m.title)\u{201D}?"; a.informativeText = "Its transcript and notes are removed from this Mac."
        a.addButton(withTitle: "Delete"); a.addButton(withTitle: "Cancel")
        guard a.runModal() == .alertFirstButtonReturn else { return }
        Task { await mc.delete(m.id); open = nil }
    }
}
