import SwiftUI
import JarvisCore

/// Tasks → Routines: reminders and the daily brief. They only ever notify you; they never act.
struct RoutinesSection: View {
    @Environment(AppModel.self) private var model
    var body: some View {
        let rm = model.routines
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Routines").font(.title2.bold())
                Spacer()
                if let l = rm.list {
                    Button(l.paused ? "Resume all" : "Pause all") { Task { await rm.setPaused(!l.paused) } }.buttonStyle(GlassButtonStyle())
                }
                Menu {
                    Button("Reminder") { rm.editing = .init(id: UUID().uuidString, routineID: nil, draft: RoutineDraft(kind: "reminder")) }
                    Button("Daily brief") { rm.editing = .init(id: UUID().uuidString, routineID: nil,
                                                               draft: RoutineDraft(kind: "brief", title: "Daily brief", schedule: RoutineSchedule(type: "daily", at: "07:30"))) }
                } label: { Label("New", systemImage: "plus") }.menuStyle(.borderlessButton).fixedSize()
            }
            Text("Reminders show a notification at the time you choose. A daily brief is written by a model on this Mac from your saved memories and knowledge-base notes. Routines never take actions.")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if rm.list?.paused == true { SettingStatus(text: "All routines are paused. They stay paused after a restart until you resume them.", kind: .warning) }
            if !RoutinesModel.canNotify { SettingStatus(text: "This development build can't show macOS notifications; they appear in the list below.", kind: .info) }
            else if rm.notificationsAllowed == false { SettingStatus(text: "Notifications are off for ArjunOS. Turn them on in System Settings → Notifications.", kind: .warning) }
            if let e = rm.error { SettingStatus(text: e, kind: .warning) }
            if let l = rm.list, l.routines.isEmpty { Text("No routines yet.").foregroundStyle(.secondary) }
            ForEach(rm.list?.routines ?? []) { r in RoutineRow(r: r) }
            if !rm.recent.isEmpty {
                HStack { Text("Recent").font(.headline); Spacer(); Button("Clear") { Task { await rm.clearHistory() } }.buttonStyle(.link) }.padding(.top, 8)
                ForEach(rm.recent) { n in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack { Text(n.title).font(.subheadline.bold()); Spacer()
                            Text(Date(timeIntervalSince1970: n.created).formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(.secondary) }
                        if n.kind == "brief" { RichText(key: n.id, markdown: n.body) } else { Text(n.body).font(.callout) }
                    }
                    .padding(12).frame(maxWidth: .infinity, alignment: .leading).liquidGlass(in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                }
            }
        }
        .task { rm.attach(model); await rm.refresh() }
        .sheet(item: Binding(get: { rm.editing }, set: { rm.editing = $0 })) { e in RoutineEditor(editor: e) }
    }
}

private struct RoutineRow: View {
    @Environment(AppModel.self) private var model
    let r: RoutineItem
    @State private var confirmDelete = false
    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: r.kind == "brief" ? "sun.horizon.fill" : "bell.fill").foregroundStyle(r.kind == "brief" ? .orange : Theme.accent).frame(width: 22)
            VStack(alignment: .leading, spacing: 3) {
                Text(r.title).font(.body.bold())
                Text(r.schedule.summary + (r.nextRun.map { " · next " + Date(timeIntervalSince1970: $0).formatted(date: .abbreviated, time: .shortened) } ?? (r.enabled ? "" : " · off")))
                    .font(.caption).foregroundStyle(.secondary)
                if let o = r.outcomeText, let t = r.lastRun { Text("\(o) \(Date(timeIntervalSince1970: t).formatted(.relative(presentation: .named)))").font(.caption2).foregroundStyle(.tertiary) }
            }
            Spacer()
            Toggle("", isOn: Binding(get: { r.enabled }, set: { v in Task { await model.routines.toggle(r, v) } })).labelsHidden().toggleStyle(.switch)
            Menu {
                Button("Run now") { Task { await model.routines.runNow(r.id) } }
                Button("Edit…") { model.routines.editing = .init(id: r.id, routineID: r.id, draft: RoutineDraft(r)) }
                Divider()
                Button("Delete…", role: .destructive) { confirmDelete = true }
            } label: { Image(systemName: "ellipsis.circle") }.menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
        }
        .padding(12).liquidGlass(in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .confirmationDialog("Delete “\(r.title)”?", isPresented: $confirmDelete) {
            Button("Delete", role: .destructive) { Task { await model.routines.delete(r.id) } }
        }
    }
}

private struct RoutineEditor: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State var editor: RoutinesModel.RoutineDraftEditor
    @State private var time = Date()
    @State private var day = Date()

    var body: some View {
        let d = editor.draft
        VStack(alignment: .leading, spacing: 14) {
            Text(editor.routineID == nil ? (d.kind == "brief" ? "New daily brief" : "New reminder") : "Edit routine").font(.title3.bold())
            TextField("Title", text: $editor.draft.title).textFieldStyle(.roundedBorder)
            TextField(d.kind == "brief" ? "Anything to include? (optional)" : "Message (optional)", text: $editor.draft.message, axis: .vertical)
                .lineLimit(2...5).textFieldStyle(.roundedBorder)
            Picker("Repeat", selection: $editor.draft.schedule.type) {
                Text("Once").tag("once"); Text("Every day").tag("daily"); Text("Weekdays").tag("weekdays"); Text("On some days").tag("weekly"); Text("Every few minutes or hours").tag("interval")
            }
            if d.schedule.type == "interval" {
                Stepper("Every \(d.schedule.everyMinutes) minutes", value: $editor.draft.schedule.everyMinutes, in: 5...10080, step: 5)
            } else {
                HStack {
                    if d.schedule.type == "once" { DatePicker("Date", selection: $day, displayedComponents: .date) }
                    DatePicker("Time", selection: $time, displayedComponents: .hourAndMinute)
                }
                if d.schedule.type == "weekly" {
                    HStack(spacing: 6) {
                        ForEach(0..<7, id: \.self) { i in
                            let on = d.schedule.days.contains(i)
                            Button(RoutineSchedule.weekdayNames[i]) {
                                if on { editor.draft.schedule.days.removeAll { $0 == i } } else { editor.draft.schedule.days.append(i) }
                            }.buttonStyle(GlassButtonStyle(prominent: on))
                        }
                    }
                }
            }
            if d.kind == "brief" {
                Toggle("Only when the Mac is on power", isOn: $editor.draft.acOnly)
                Picker("Model", selection: $editor.draft.model) {
                    Text("Automatic (a local model)").tag("")
                    ForEach(model.chatModels.filter { $0.local != false }) { m in Text(AppModel.shortModelName(m.modelID ?? "")).tag("\(m.endpoint)|\(m.modelID ?? "")") }
                }
                Text("If less than \(d.minFreeMb / 1000) GB of memory is free, the brief waits and tries again a little later.").font(.caption).foregroundStyle(.secondary)
            }
            ForEach(d.problems, id: \.self) { SettingStatus(text: $0, kind: .warning) }
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).buttonStyle(GlassButtonStyle())
                Button("Save") { Task { await model.routines.save(editor) } }.keyboardShortcut(.defaultAction)
                    .buttonStyle(GlassButtonStyle(prominent: true)).disabled(!d.problems.isEmpty)
            }
        }
        .padding(22).frame(width: 460)
        .onAppear {
            let f = DateFormatter(); f.dateFormat = "HH:mm"; time = f.date(from: d.schedule.at).map { merge(Date(), $0) } ?? Date()
            let g = DateFormatter(); g.dateFormat = "yyyy-MM-dd"; day = g.date(from: d.schedule.date) ?? Date()
            sync()
        }
        .onChange(of: time) { _, _ in sync() }
        .onChange(of: day) { _, _ in sync() }
    }
    private func merge(_ day: Date, _ t: Date) -> Date {
        let c = Calendar.current, hm = c.dateComponents([.hour, .minute], from: t)
        return c.date(bySettingHour: hm.hour ?? 8, minute: hm.minute ?? 0, second: 0, of: day) ?? day
    }
    private func sync() {
        let f = DateFormatter(); f.dateFormat = "HH:mm"; editor.draft.schedule.at = f.string(from: time)
        let g = DateFormatter(); g.dateFormat = "yyyy-MM-dd"; editor.draft.schedule.date = g.string(from: day)
    }
}
