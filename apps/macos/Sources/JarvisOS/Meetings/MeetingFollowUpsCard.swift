// SPDX-License-Identifier: AGPL-3.0-only
import EventKit
import JarvisCore
import SwiftUI

/// Under a finished meeting's notes: its action items as draft to-dos. Nothing goes into Reminders until the user ticks the ones
/// they want, edits them if needed and presses "Add to Reminders". Then the bridge is told which were added so they show as done.
struct MeetingFollowUpsCard: View {
    @Environment(AppModel.self) private var model
    let meetingID: String
    let meetingTitle: String
    var notesKey: Int = 0                      // changes when the notes are rewritten (Try again), so the drafts reload

    struct Draft: Identifiable, Equatable {
        let id: String
        var title: String
        var owner: String
        var due: Date?
        var dueText: String?
        var picked: Bool
        var saved: Bool
    }

    @State private var drafts: [Draft] = []
    @State private var loaded = false
    @State private var saving = false
    @State private var status: (String, SettingStatus.Kind)?

    private var picked: [Draft] { drafts.filter { $0.picked && !$0.saved && !$0.title.trimmingCharacters(in: .whitespaces).isEmpty } }

    var body: some View {
        WorkspaceCard {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Label("Follow-ups", systemImage: "checklist").font(.headline)
                    Spacer()
                    if !drafts.isEmpty {
                        Button(saving ? "Adding…" : picked.isEmpty ? "Add to Reminders" : "Add \(picked.count) to Reminders") { Task { await addPicked() } }
                            .buttonStyle(GlassButtonStyle(prominent: true)).disabled(picked.isEmpty || saving)
                    }
                }
                if !loaded {
                    ProgressView().controlSize(.small)
                } else if drafts.isEmpty {
                    Text("These notes have no action items, so there's nothing to add.").font(.callout).foregroundStyle(.secondary)
                } else {
                    Text("Drafted from the notes' action items. Tick the ones to keep and edit them; nothing is saved until you press Add.")
                        .font(.caption).foregroundStyle(.secondary)
                    ForEach($drafts) { $d in row($d) }
                }
                if let s = status { SettingStatus(text: s.0, kind: s.1) }
            }
        }
        .task(id: "\(meetingID)-\(notesKey)") { await load() }
    }

    @ViewBuilder private func row(_ d: Binding<Draft>) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            if d.wrappedValue.saved {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green).help("Added to Reminders")
            } else {
                Toggle("", isOn: d.picked).toggleStyle(.checkbox).labelsHidden()
            }
            VStack(alignment: .leading, spacing: 3) {
                TextField("To-do", text: d.title).textFieldStyle(.plain).disabled(d.wrappedValue.saved)
                    .foregroundStyle(d.wrappedValue.saved ? .secondary : .primary)
                HStack(spacing: 8) {
                    if !d.wrappedValue.owner.isEmpty { Text(d.wrappedValue.owner) }
                    if d.wrappedValue.saved {
                        Text("Added to Reminders")
                    } else if let due = d.wrappedValue.due {
                        DatePicker("Due", selection: Binding(get: { due }, set: { d.wrappedValue.due = $0 }), displayedComponents: .date)
                            .labelsHidden().controlSize(.small).fixedSize()
                        Button("No date") { d.wrappedValue.due = nil }.buttonStyle(.link)
                    } else {
                        Button("Add a date") { d.wrappedValue.due = Calendar.current.startOfDay(for: Date().addingTimeInterval(86_400)) }.buttonStyle(.link)
                    }
                }.font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func load() async {
        guard let c = model.bridge else { loaded = true; return }
        do { apply(try await c.meetingFollowUps(meetingID)); status = nil }
        catch { status = ("Couldn't draft follow-ups: \(error.localizedDescription)", .bad) }
        loaded = true
    }

    private func apply(_ f: MeetingFollowUps) {
        let edits = Dictionary(uniqueKeysWithValues: drafts.map { ($0.id, $0) })
        drafts = f.items.map { i in
            if let e = edits[i.id], !i.saved { return e }                     // keep what the user already edited
            return Draft(id: i.id, title: i.title, owner: i.owner, due: i.dueDate, dueText: i.dueText, picked: i.mine && !i.saved, saved: i.saved)
        }
    }

    /// The user's press is the approval for exactly the ticked to-dos.
    private func addPicked() async {
        let chosen = picked
        guard !chosen.isEmpty else { return }
        saving = true; defer { saving = false }
        let store = EKEventStore()
        if EKEventStore.authorizationStatus(for: .reminder) != .fullAccess {
            let ok = (try? await store.requestFullAccessToReminders()) ?? false
            guard ok else {
                status = ("ArjunOS may not use Reminders. Allow it in System Settings → Privacy & Security → Reminders.", .warning); return
            }
        }
        guard let list = store.defaultCalendarForNewReminders() else { status = ("There's no Reminders list to add to. Make one in Reminders first.", .warning); return }
        var done: [BridgeClient.SavedFollowUp] = []
        let iso = DateFormatter(); iso.calendar = Calendar(identifier: .gregorian); iso.locale = Locale(identifier: "en_US_POSIX"); iso.dateFormat = "yyyy-MM-dd"
        for d in chosen {
            let r = EKReminder(eventStore: store)
            r.title = d.title.trimmingCharacters(in: .whitespacesAndNewlines); r.calendar = list
            r.notes = "From the meeting \u{201C}\(meetingTitle)\u{201D} (ArjunOS)."
            if let due = d.due { r.dueDateComponents = Calendar.current.dateComponents([.year, .month, .day], from: due) }
            do { try store.save(r, commit: false); done.append(.init(id: d.id, title: r.title, due: d.due.map(iso.string(from:)))) }
            catch { status = ("Couldn't add \u{201C}\(d.title)\u{201D}: \(error.localizedDescription)", .bad) }
        }
        do { try store.commit() } catch { status = ("Reminders didn't save: \(error.localizedDescription)", .bad); return }
        guard !done.isEmpty else { return }
        if let c = model.bridge, let f = try? await c.markFollowUpsSaved(meetingID, done) { apply(f) }
        else { for d in done { if let i = drafts.firstIndex(where: { $0.id == d.id }) { drafts[i].saved = true; drafts[i].picked = false } } }
        status = ("Added \(done.count) to \(list.title) in Reminders.", .good)
    }
}
