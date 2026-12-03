// SPDX-License-Identifier: AGPL-3.0-only
// Calendar and reminders on the Mac's own Calendar and Reminders (EventKit), with Odysseus's manage_calendar
// event extraction for quick add. See NOTICE.
import SwiftUI
import EventKit
import JarvisCore

/// One thing shown in a month cell: a timed event, an all-day event, or a reminder with a due date.
struct CalItem: Identifiable {
    enum Kind { case allDay, timed, reminder; var order: Int { switch self { case .allDay: 0; case .timed: 1; case .reminder: 2 } } }
    let id: String
    let title: String
    let color: CGColor
    let kind: Kind
    let start: Date
    var event: EKEvent? = nil
    var reminder: EKReminder? = nil
}

/// An event or reminder being written before it is saved.
struct EventDraft: Equatable {
    var title = ""
    var start = Date()
    var end = Date().addingTimeInterval(3600)
    var allDay = false
    var location = ""
    var notes = ""
    var alertMinutes: Int?
    var rrule: String?
    var calendarID: String?
}

/// EventKit results handed from the background load to the main actor (read-only there).
private struct EventLoad: @unchecked Sendable { let calendars: [EKCalendar]; let sources: [String]; let events: [EKEvent] }

@MainActor @Observable
final class CalendarModel {
    /// One store for the app: creating an EKEventStore is slow, and the page used to make a new one on every visit.
    static let sharedStore = EKEventStore()
    let store = CalendarModel.sharedStore
    @ObservationIgnored private var loadGeneration = 0
    var eventsAccess = false
    var remindersAccess = false
    var asked = false
    /// The first day of the month on screen, and the day whose agenda is shown on the right.
    var monthStart: Date = CalendarModel.firstOfMonth(Date())
    var selectedDay: Date = Calendar.current.startOfDay(for: Date())
    var events: [EKEvent] = []
    /// What each grid day shows, worked out once per reload (never per cell render).
    private(set) var cells: [Date: [CalItem]] = [:]
    var editing: EKEvent?                       // the event the editor is changing (nil = a new event)
    var reminders: [EKReminder] = []
    var calendars: [EKCalendar] = []
    /// The accounts whose calendars are read ("iCloud", "Exchange", …), shown under the month so a missing one is easy to spot.
    var sourceNames: [String] = []
    var quick = ""
    var modelRef: String?
    var draft: EventDraft?
    var question: String?
    var newReminder = ""
    var reminderDue: Date?
    var busy = false
    var error: String?

    func start() async {
        let ev = EKEventStore.authorizationStatus(for: .event), rem = EKEventStore.authorizationStatus(for: .reminder)
        eventsAccess = ev == .fullAccess; remindersAccess = rem == .fullAccess
        asked = ev != .notDetermined && rem != .notDetermined
        reload()
    }

    func requestAccess() async {
        do { eventsAccess = try await store.requestFullAccessToEvents() } catch { self.error = error.localizedDescription }
        do { remindersAccess = try await store.requestFullAccessToReminders() } catch { self.error = error.localizedDescription }
        asked = true; reload()
    }

    static func firstOfMonth(_ d: Date) -> Date {
        let cal = Calendar.current
        return cal.date(from: cal.dateComponents([.year, .month], from: d)) ?? cal.startOfDay(for: d)
    }

    /// The first day shown in the grid: the start of the week that holds the 1st (follows the Mac's first weekday).
    var gridStart: Date {
        let cal = Calendar.current
        let wd = cal.component(.weekday, from: monthStart)
        let back = (wd - cal.firstWeekday + 7) % 7
        return cal.date(byAdding: .day, value: -back, to: monthStart) ?? monthStart
    }
    /// Six weeks, always, so the grid never jumps in height.
    var gridDays: [Date] { (0..<42).compactMap { Calendar.current.date(byAdding: .day, value: $0, to: gridStart) } }

    func reload() {
        let cal = Calendar.current
        let start = gridStart
        let end = cal.date(byAdding: .day, value: 42, to: start)!
        if eventsAccess {
            // EventKit reads (source refresh, calendars, six weeks of events) run off the main thread; only the newest load is applied.
            loadGeneration &+= 1
            let gen = loadGeneration, store = store
            Task { [weak self] in
                let loaded = await Task.detached(priority: .userInitiated) { () -> EventLoad in
                    store.refreshSourcesIfNecessary()          // picks up accounts added since launch (e.g. a school Exchange account)
                    let all = store.calendars(for: .event)
                    let evs = store.events(matching: store.predicateForEvents(withStart: start, end: end, calendars: nil)).sorted { $0.startDate < $1.startDate }
                    return EventLoad(calendars: all.filter(\.allowsContentModifications), sources: Array(Set(all.map { $0.source.title })).sorted(), events: evs)
                }.value
                guard let self, gen == self.loadGeneration else { return }
                self.calendars = loaded.calendars; self.sourceNames = loaded.sources; self.events = loaded.events
                self.rebuildCells()
            }
        } else { events = []; rebuildCells() }
        if remindersAccess {
            store.fetchReminders(matching: store.predicateForIncompleteReminders(withDueDateStarting: nil, ending: nil, calendars: nil)) { rs in
                let sorted = (rs ?? []).sorted { a, b in
                    switch (a.dueDateComponents?.date, b.dueDateComponents?.date) {
                    case let (x?, y?): return x < y
                    case (_?, nil): return true
                    case (nil, _?): return false
                    default: return (a.title ?? "") < (b.title ?? "")
                    }
                }
                Task { @MainActor in self.reminders = Array(sorted.prefix(200)); self.rebuildCells() }
            }
        }
    }

    /// Groups events (on every day they cover) and dated reminders by grid day. All-day first, then by time.
    private func rebuildCells() {
        let cal = Calendar.current
        let days = gridDays
        guard let first = days.first, let last = days.last, let gridEnd = cal.date(byAdding: .day, value: 1, to: last) else { cells = [:]; return }
        var out: [Date: [CalItem]] = [:]
        for e in events {
            var d = max(cal.startOfDay(for: e.startDate), first)
            let stop = min(e.endDate, gridEnd)
            var guardCount = 0
            repeat {
                out[d, default: []].append(CalItem(id: e.calendarItemIdentifier + "@\(d.timeIntervalSince1970)", title: e.title ?? "",
                                                   color: e.calendar.cgColor, kind: e.isAllDay ? .allDay : .timed, start: e.startDate, event: e))
                guard let next = cal.date(byAdding: .day, value: 1, to: d) else { break }
                d = next; guardCount += 1
            } while d < stop && guardCount < 42
        }
        for r in reminders {
            guard let due = r.dueDateComponents?.date, due >= first, due < gridEnd else { continue }
            out[cal.startOfDay(for: due), default: []].append(CalItem(id: r.calendarItemIdentifier, title: r.title ?? "", color: r.calendar.cgColor,
                                                                    kind: .reminder, start: due, reminder: r))
        }
        for k in out.keys {
            out[k]?.sort { a, b in a.kind.order != b.kind.order ? a.kind.order < b.kind.order : a.start < b.start }
        }
        cells = out
    }

    func shiftMonth(_ months: Int) {
        let cal = Calendar.current
        if months == 0 { monthStart = Self.firstOfMonth(Date()); selectedDay = cal.startOfDay(for: Date()) }
        else {
            monthStart = cal.date(byAdding: .month, value: months, to: monthStart).map(Self.firstOfMonth) ?? monthStart
            if !cal.isDate(selectedDay, equalTo: monthStart, toGranularity: .month) { selectedDay = monthStart }
        }
        reload()
    }

    /// Clicking a day in another month moves the grid there.
    func select(_ day: Date) {
        selectedDay = day
        if !Calendar.current.isDate(day, equalTo: monthStart, toGranularity: .month) { monthStart = Self.firstOfMonth(day); reload() }
    }

    var selectedItems: [CalItem] { cells[selectedDay] ?? [] }

    // ---- quick add (Odysseus extraction on your model, then you check and save) ----
    func quickAdd(_ app: AppModel) {
        let text = quick.trimmingCharacters(in: .whitespacesAndNewlines)
        guard text.count >= 2, let c = app.bridge, let m = modelRef ?? ModelRefs.all(app).first?.ref else { error = "Pick a model first."; return }
        busy = true; error = nil; question = nil
        Task {
            defer { busy = false }
            do {
                let e = try await c.parseEvent(text, model: m)
                if let q = e.missing { question = q; return }
                let allDay = e.allDay ?? false
                guard let s = ParsedEvent.date(e.start, allDay: allDay) else { question = "When should it be?"; return }
                var end = ParsedEvent.date(e.end, allDay: allDay) ?? s.addingTimeInterval(allDay ? 86400 : 3600)
                if allDay { end = end.addingTimeInterval(-1) }                 // Calendar's all-day end is the last day itself
                draft = EventDraft(title: e.summary ?? text, start: s, end: end, allDay: allDay, location: e.location ?? "", notes: e.notes ?? "",
                                   alertMinutes: e.reminderMinutes, rrule: e.rrule, calendarID: store.defaultCalendarForNewEvents?.calendarIdentifier)
                quick = ""
            } catch { self.error = error.localizedDescription }
        }
    }

    /// A new event: on the selected day at the next full hour (today) or 9:00 (another day).
    func newEvent() {
        let cal = Calendar.current
        let start: Date
        if cal.isDateInToday(selectedDay) {
            start = cal.nextDate(after: Date(), matching: DateComponents(minute: 0), matchingPolicy: .nextTime) ?? Date()
        } else {
            start = cal.date(bySettingHour: 9, minute: 0, second: 0, of: selectedDay) ?? selectedDay
        }
        editing = nil
        draft = EventDraft(start: start, end: start.addingTimeInterval(3600), calendarID: store.defaultCalendarForNewEvents?.calendarIdentifier)
    }

    /// Opens an existing event in the editor.
    func edit(_ e: EKEvent) {
        guard e.calendar.allowsContentModifications else { error = "\"\(e.calendar.title)\" is read-only, so this event can't be changed here."; return }
        editing = e
        let alert = e.alarms?.first.map { Int(-$0.relativeOffset / 60) }
        draft = EventDraft(title: e.title ?? "", start: e.startDate, end: e.endDate, allDay: e.isAllDay, location: e.location ?? "", notes: e.notes ?? "",
                           alertMinutes: alert, rrule: nil, calendarID: e.calendar.calendarIdentifier)
    }

    func cancelEdit() { draft = nil; editing = nil }

    func save(_ d: EventDraft) {
        let existing = editing
        let e = existing ?? EKEvent(eventStore: store)
        e.title = d.title; e.startDate = d.start; e.endDate = max(d.end, d.start); e.isAllDay = d.allDay
        e.location = d.location.isEmpty ? nil : d.location; e.notes = d.notes.isEmpty ? nil : d.notes
        e.calendar = d.calendarID.flatMap { store.calendar(withIdentifier: $0) } ?? e.calendar ?? store.defaultCalendarForNewEvents
        if existing != nil { for a in e.alarms ?? [] { e.removeAlarm(a) } }
        if let m = d.alertMinutes { e.addAlarm(EKAlarm(relativeOffset: TimeInterval(-60 * m))) }
        if existing == nil, let r = SimpleRecurrence.parse(d.rrule) {
            let f: EKRecurrenceFrequency = switch r.frequency { case .daily: .daily; case .weekly: .weekly; case .monthly: .monthly; case .yearly: .yearly }
            let days = r.weekdays.compactMap { EKWeekday(rawValue: $0) }.map { EKRecurrenceDayOfWeek($0) }
            e.addRecurrenceRule(EKRecurrenceRule(recurrenceWith: f, interval: r.interval, daysOfTheWeek: days.isEmpty ? nil : days, daysOfTheMonth: nil,
                                                 monthsOfTheYear: nil, weeksOfTheYear: nil, daysOfTheYear: nil, setPositions: nil,
                                                 end: r.count.map { EKRecurrenceEnd(occurrenceCount: $0) }))
        }
        do {
            try store.save(e, span: existing != nil && e.hasRecurrenceRules ? .thisEvent : .futureEvents, commit: true)
            draft = nil; editing = nil
            selectedDay = Calendar.current.startOfDay(for: d.start)
            monthStart = Self.firstOfMonth(d.start)
            reload()
        } catch { self.error = error.localizedDescription }
    }

    func delete(_ e: EKEvent) {
        do {
            try store.remove(e, span: .thisEvent, commit: true)
            if editing?.calendarItemIdentifier == e.calendarItemIdentifier { cancelEdit() }
            reload()
        } catch { self.error = error.localizedDescription }
    }

    // ---- reminders ----
    func addReminder() {
        let t = newReminder.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty, let list = store.defaultCalendarForNewReminders() else { return }
        let r = EKReminder(eventStore: store); r.title = t; r.calendar = list
        if let due = reminderDue {
            r.dueDateComponents = Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: due)
            r.addAlarm(EKAlarm(absoluteDate: due))
        }
        do { try store.save(r, commit: true); newReminder = ""; reminderDue = nil; reload() } catch { self.error = error.localizedDescription }
    }

    func complete(_ r: EKReminder) {
        r.isCompleted = true
        do { try store.save(r, commit: true); reminders.removeAll { $0.calendarItemIdentifier == r.calendarItemIdentifier }; rebuildCells() } catch { self.error = error.localizedDescription }
    }
}

/// Calendar: a month grid in the style of the Calendar app (one LazyVGrid, light cells), the selected day's agenda,
/// and Reminders. Events and reminders are the Mac's own (EventKit), in their calendars' colours.
struct CalendarTab: View {
    @Environment(AppModel.self) private var model
    @State private var cm = CalendarModel()
    @State private var deleting: EKEvent?

    var body: some View {
        @Bindable var c = cm
        VStack(alignment: .leading, spacing: 12) {
            if !cm.eventsAccess && !cm.remindersAccess {
                VStack(alignment: .leading, spacing: 12) {
                    Text("Calendar").font(.largeTitle.bold())
                    WorkspaceCard {
                        VStack(alignment: .leading, spacing: 10) {
                            Text("Use your Mac's Calendar and Reminders").font(.headline)
                            Text("\(AppName.current) reads and adds events and reminders in the Calendar and Reminders apps, so they stay in sync with your iPhone through iCloud. Nothing leaves this Mac unless you pick a hosted model for quick add and allowed sharing personal context.")
                                .foregroundStyle(.secondary)
                            if cm.asked {
                                SettingStatus(text: "Access was turned off. Turn on ArjunOS under System Settings → Privacy & Security → Calendars and Reminders.", kind: .warning)
                                Button("Open Privacy settings") { NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Calendars")!) }.buttonStyle(GlassButtonStyle())
                            } else {
                                Button("Allow access") { Task { await cm.requestAccess() } }.buttonStyle(GlassButtonStyle(prominent: true))
                            }
                        }
                    }
                }
            } else {
                header
                HStack(spacing: 8) {
                    TextField("Add an event: \"lunch with Asha next Friday at 1, remind me 30 min before\"", text: $c.quick)
                        .textFieldStyle(.plain).glassField().onSubmit { cm.quickAdd(model) }
                    ModelRefPicker(title: "Model", selection: $c.modelRef)
                    Button("Add") { cm.quickAdd(model) }.buttonStyle(GlassButtonStyle(prominent: true)).disabled(cm.quick.count < 2 || cm.busy || !cm.eventsAccess)
                    Button { cm.newEvent() } label: { Image(systemName: "plus") }.buttonStyle(GlassButtonStyle()).help("New event on the selected day").disabled(!cm.eventsAccess)
                    if cm.busy { ProgressView().controlSize(.small) }
                }
                if cm.eventsAccess, !cm.sourceNames.isEmpty {
                    Text("Calendars from: " + cm.sourceNames.joined(separator: ", "))
                        .font(.caption).foregroundStyle(.secondary)
                        .help("A school or work account missing here? Turn on Calendars for it in System Settings → Internet Accounts.")
                }
                if let q = cm.question { SettingStatus(text: q, kind: .info) }
                if let e = cm.error { SettingStatus(text: e, kind: .bad) }
                if let d = cm.draft { EventEditor(cm: cm, draft: d, onDelete: { e in deleting = e }) }
                HStack(alignment: .top, spacing: 12) {
                    MonthGrid(cm: cm).frame(maxWidth: .infinity, maxHeight: .infinity)
                    VStack(spacing: 12) {
                        dayAgenda
                        remindersPane.frame(maxHeight: .infinity)
                    }
                    .frame(width: 290)
                }
            }
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .task { await cm.start() }
        .onReceive(NotificationCenter.default.publisher(for: .EKEventStoreChanged)) { _ in cm.reload() }
        .confirmationDialog("Delete this event?", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })) {
            Button("Delete \"\(deleting?.title ?? "")\"", role: .destructive) { if let e = deleting { cm.delete(e) }; deleting = nil }
        } message: { Text("It's removed from Calendar on all your devices.") }
    }

    /// "November 2026" (month bold, year regular) with ‹ Today › on the right.
    private var header: some View {
        HStack(alignment: .firstTextBaseline) {
            (Text(cm.monthStart.formatted(.dateTime.month(.wide))).fontWeight(.bold) + Text(" " + cm.monthStart.formatted(.dateTime.year())).fontWeight(.regular))
                .font(.system(size: 30))
            Spacer()
            HStack(spacing: 0) {
                Button { cm.shiftMonth(-1) } label: { Image(systemName: "chevron.left").frame(width: 26, height: 22).contentShape(Rectangle()) }
                    .help("Previous month")
                Rectangle().fill(Theme.hairline).frame(width: 1, height: 16)
                Button { cm.shiftMonth(0) } label: { Text("Today").padding(.horizontal, 10).frame(height: 22).contentShape(Rectangle()) }
                Rectangle().fill(Theme.hairline).frame(width: 1, height: 16)
                Button { cm.shiftMonth(1) } label: { Image(systemName: "chevron.right").frame(width: 26, height: 22).contentShape(Rectangle()) }
                    .help("Next month")
            }
            .buttonStyle(.plain).font(.callout)
            .background(Color.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 7))
            .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(Theme.hairline))
        }
    }

    /// The selected day: its events (click to edit, right-click to delete) and the reminders due that day.
    private var dayAgenda: some View {
        WorkspaceCard {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(cm.selectedDay.formatted(.dateTime.weekday(.wide).month(.wide).day())).font(.headline)
                        .foregroundStyle(Calendar.current.isDateInToday(cm.selectedDay) ? Color.red : Color.primary)
                    Spacer()
                    Button { cm.newEvent() } label: { Image(systemName: "plus") }.buttonStyle(.plain).foregroundStyle(.secondary)
                        .help("New event on this day").disabled(!cm.eventsAccess)
                }
                let items = cm.selectedItems
                if items.isEmpty { Text("Nothing planned").font(.callout).foregroundStyle(.tertiary) }
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 6) {
                        ForEach(items) { it in agendaRow(it) }
                    }
                }
                .frame(maxHeight: 220)
            }
        }
    }

    @ViewBuilder private func agendaRow(_ it: CalItem) -> some View {
        let color = Color(cgColor: it.color)
        if let e = it.event {
            Button { cm.edit(e) } label: {
                HStack(alignment: .top, spacing: 8) {
                    RoundedRectangle(cornerRadius: 1.5).fill(color).frame(width: 3, height: 30)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(e.title ?? "").lineLimit(2)
                        Text(e.isAllDay ? "All day" : e.startDate.formatted(date: .omitted, time: .shortened) + " – " + e.endDate.formatted(date: .omitted, time: .shortened))
                            .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                        if let l = e.location, !l.isEmpty { Text(l).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                    }
                    Spacer(minLength: 0)
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .contextMenu {
                Button("Edit…") { cm.edit(e) }
                Button("Delete", role: .destructive) { deleting = e }
            }
        } else if let r = it.reminder {
            HStack(spacing: 8) {
                Button { cm.complete(r) } label: { Image(systemName: "circle").foregroundStyle(color) }.buttonStyle(.plain).help("Mark done")
                VStack(alignment: .leading, spacing: 1) {
                    Text(r.title ?? "").lineLimit(2)
                    if r.dueDateComponents?.hour != nil { Text(it.start.formatted(date: .omitted, time: .shortened)).font(.caption).foregroundStyle(.secondary) }
                }
            }
        }
    }

    private var remindersPane: some View {
        @Bindable var c = cm
        return WorkspaceCard {
            VStack(alignment: .leading, spacing: 8) {
                Text("Reminders").font(.headline)
                if !cm.remindersAccess { SettingStatus(text: "Reminders access is off.", kind: .warning) }
                else {
                    TextField("New reminder", text: $c.newReminder).textFieldStyle(.plain).glassField().onSubmit { cm.addReminder() }
                    HStack {
                        Toggle("Due", isOn: Binding(get: { cm.reminderDue != nil }, set: { cm.reminderDue = $0 ? Date().addingTimeInterval(3600) : nil })).toggleStyle(.checkbox)
                        if cm.reminderDue != nil { DatePicker("", selection: Binding(get: { cm.reminderDue ?? Date() }, set: { cm.reminderDue = $0 })).labelsHidden() }
                    }
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 6) {
                            if cm.reminders.isEmpty { Text("All done.").foregroundStyle(.secondary) }
                            ForEach(cm.reminders, id: \.calendarItemIdentifier) { r in
                                HStack(alignment: .top, spacing: 8) {
                                    Button { cm.complete(r) } label: { Image(systemName: "circle").foregroundStyle(Color(cgColor: r.calendar.cgColor)) }.buttonStyle(.plain).help("Mark done")
                                    VStack(alignment: .leading, spacing: 1) {
                                        Text(r.title ?? "").lineLimit(2)
                                        if let due = r.dueDateComponents?.date {
                                            Text(due.formatted(date: .abbreviated, time: r.dueDateComponents?.hour == nil ? .omitted : .shortened))
                                                .font(.caption).foregroundStyle(due < Date() ? .red : .secondary)
                                        }
                                    }
                                }
                                .contentShape(Rectangle())
                                .onTapGesture { if let due = r.dueDateComponents?.date { cm.select(Calendar.current.startOfDay(for: due)) } }
                            }
                        }
                    }
                }
            }
        }
    }
}

/// Sun–Sat headers and six equal week rows with thin grid lines. Each cell is a plain value view (no observation of its own).
private struct MonthGrid: View {
    let cm: CalendarModel
    private let columns = Array(repeating: GridItem(.flexible(), spacing: 0), count: 7)

    var body: some View {
        let cal = Calendar.current
        let symbols = cal.shortWeekdaySymbols
        let order = (0..<7).map { (cal.firstWeekday - 1 + $0) % 7 }
        let days = cm.gridDays
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                ForEach(order, id: \.self) { i in
                    Text(symbols[i]).font(.caption.weight(.medium)).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .trailing).padding(.trailing, 8).padding(.bottom, 4)
                }
            }
            GeometryReader { geo in
                let h = max(geo.size.height / 6, 44)
                LazyVGrid(columns: columns, spacing: 0) {
                    ForEach(Array(days.enumerated()), id: \.element) { i, day in
                        DayCell(day: day,
                                inMonth: cal.isDate(day, equalTo: cm.monthStart, toGranularity: .month),
                                isToday: cal.isDateInToday(day),
                                selected: cal.isDate(day, inSameDayAs: cm.selectedDay),
                                items: cm.cells[day] ?? [],
                                height: h,
                                firstColumn: i % 7 == 0)
                            .onTapGesture { cm.select(day) }
                    }
                }
            }
            .frame(minHeight: 6 * 64)
            .overlay(alignment: .bottom) { Rectangle().fill(Theme.hairline).frame(height: 1) }
        }
    }
}

private struct DayCell: View {
    let day: Date
    let inMonth: Bool
    let isToday: Bool
    let selected: Bool
    let items: [CalItem]
    let height: CGFloat
    let firstColumn: Bool

    var body: some View {
        let rows = max(1, min(4, Int((height - 28) / 17)))            // about 3 items, then "+N more"
        let overflow = items.count > rows
        let shown = overflow ? Array(items.prefix(rows - 1)) : items
        VStack(alignment: .leading, spacing: 2) {
            HStack {
                Spacer(minLength: 0)
                Text(day.formatted(.dateTime.day()))
                    .font(.system(size: 12, weight: isToday ? .semibold : .regular)).monospacedDigit()
                    .foregroundStyle(isToday ? Color.white : (inMonth ? Color.primary : Color.secondary.opacity(0.6)))
                    .frame(minWidth: 22, minHeight: 22)
                    .background { if isToday { Circle().fill(Color.red) } }
            }
            ForEach(shown) { chip($0) }
            if overflow {
                Text("+\(items.count - shown.count) more").font(.system(size: 10.5, weight: .medium)).foregroundStyle(.secondary).padding(.leading, 4)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 3).padding(.top, 3)
        .frame(maxWidth: .infinity, minHeight: height, maxHeight: height, alignment: .topLeading)
        .opacity(inMonth ? 1 : 0.55)
        .background(selected ? Theme.accent.opacity(0.12) : Color.clear)
        .overlay(alignment: .top) { Rectangle().fill(Theme.hairline).frame(height: 1) }
        .overlay(alignment: .leading) { if !firstColumn { Rectangle().fill(Theme.hairline).frame(width: 1) } }
        .contentShape(Rectangle())
    }

    @ViewBuilder private func chip(_ it: CalItem) -> some View {
        let color = Color(cgColor: it.color)
        switch it.kind {
        case .allDay:
            Text(it.title).font(.system(size: 11)).lineLimit(1)
                .padding(.horizontal, 5).padding(.vertical, 1)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(color.opacity(0.32), in: RoundedRectangle(cornerRadius: 4, style: .continuous))
        case .timed:
            HStack(spacing: 4) {
                RoundedRectangle(cornerRadius: 1).fill(color).frame(width: 3, height: 11)
                Text(it.title).font(.system(size: 11)).lineLimit(1)
                Spacer(minLength: 0)
            }
            .padding(.leading, 2)
        case .reminder:
            HStack(spacing: 4) {
                Circle().strokeBorder(color, lineWidth: 1.2).frame(width: 9, height: 9)
                Text(it.title).font(.system(size: 11)).lineLimit(1)
                Spacer(minLength: 0)
            }
            .padding(.leading, 2)
        }
    }
}

private struct EventEditor: View {
    let cm: CalendarModel
    @State var draft: EventDraft
    var onDelete: (EKEvent) -> Void = { _ in }

    var body: some View {
        WorkspaceCard {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(cm.editing == nil ? "New event" : "Edit event").font(.headline)
                    Spacer()
                    if draft.rrule != nil { Label("Repeats", systemImage: "repeat").font(.caption).foregroundStyle(.secondary) }
                    if cm.editing?.hasRecurrenceRules == true { Label("Changes apply to this occurrence", systemImage: "repeat").font(.caption).foregroundStyle(.secondary) }
                }
                TextField("Title", text: $draft.title).textFieldStyle(.plain).glassField()
                HStack {
                    Toggle("All day", isOn: $draft.allDay).toggleStyle(.checkbox)
                    DatePicker("Starts", selection: $draft.start, displayedComponents: draft.allDay ? [.date] : [.date, .hourAndMinute])
                    DatePicker("Ends", selection: $draft.end, in: draft.start..., displayedComponents: draft.allDay ? [.date] : [.date, .hourAndMinute])
                }
                HStack {
                    TextField("Location", text: $draft.location).textFieldStyle(.plain).glassField()
                    Picker("Calendar", selection: $draft.calendarID) {
                        ForEach(cm.calendars, id: \.calendarIdentifier) { c in Text(c.title).tag(Optional(c.calendarIdentifier)) }
                    }.frame(width: 220)
                    Picker("Alert", selection: $draft.alertMinutes) {
                        Text("None").tag(Int?.none)
                        ForEach([0, 5, 10, 15, 30, 60, 120, 1440], id: \.self) { m in Text(m == 0 ? "At start" : m < 60 ? "\(m) min before" : m < 1440 ? "\(m / 60) h before" : "1 day before").tag(Optional(m)) }
                        if let m = draft.alertMinutes, ![0, 5, 10, 15, 30, 60, 120, 1440].contains(m) { Text("\(m) min before").tag(Optional(m)) }
                    }.frame(width: 200)
                }
                TextField("Notes", text: $draft.notes, axis: .vertical).lineLimit(1...4).textFieldStyle(.plain).glassField()
                HStack {
                    if let ev = cm.editing { Button("Delete…", role: .destructive) { onDelete(ev) }.buttonStyle(GlassButtonStyle()) }
                    Spacer()
                    Button("Cancel") { cm.cancelEdit() }.buttonStyle(GlassButtonStyle())
                    Button(cm.editing == nil ? "Save to Calendar" : "Save changes") { cm.save(draft) }.buttonStyle(GlassButtonStyle(prominent: true)).disabled(draft.title.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
        .onChange(of: cm.draft) { _, new in if let new { draft = new } }
    }
}
