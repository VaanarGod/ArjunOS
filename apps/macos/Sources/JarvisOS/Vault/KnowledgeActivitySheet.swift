import SwiftUI
import Contacts
import JarvisCore

/// One line of the knowledge activity log (`GET /v1/knowledge/activity`). The bridge only describes items: source, chat or file name,
/// date, message count and why. It never sends message text, and a sensitive item shows only its source and folder.
struct KActivityEntry: Decodable, Identifiable {
    let at: Double
    let source: String
    let kind: String
    let label: String
    let date: Double?
    let status: String          // kept | skipped | sensitive | unreadable
    let why: String
    let messages: Int?
    let group: Bool?
    let note: String?
    let understood: String?
    let overridden: Bool?
    let keep: KAKeep?
    let entryID: String?
    var id: String { entryID ?? "\(at)-\(kind)-\(label)-\(date ?? 0)" }
    enum CodingKeys: String, CodingKey { case at, source, kind, label, date, status, why, messages, group, note, understood, overridden, keep, entryID = "id" }
}

struct KAKeep: Decodable {}

struct KActivityResponse: Decodable {
    let entries: [KActivityEntry]
    let counts: [String: Int]
}

/// The "what was kept and skipped" log, opened from the Knowledge progress block.
struct KnowledgeActivitySheet: View {
    let client: BridgeClient?
    @Environment(\.dismiss) private var dismiss
    @State private var filter = "all"
    @State private var data: KActivityResponse?
    @State private var error: String?
    @State private var confirmClear = false
    @State private var names: [String: String] = [:]
    @State private var keeping: Set<String> = []

    private static let filters: [(String, String)] = [("all", "All"), ("kept", "Kept"), ("skipped", "Skipped"), ("sensitive", "Sensitive"), ("unreadable", "Couldn't read")]

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("What was kept and skipped").font(.title3.weight(.semibold))
                Spacer()
                Button { Task { await load() } } label: { Image(systemName: "arrow.clockwise") }.buttonStyle(GlassButtonStyle()).help("Refresh")
                Button("Done") { dismiss() }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
            }
            Text("Every item ArjunOS read, newest first, with the reason. Only names, dates and reasons are shown. Message text is never stored here, only what the model understood. Codes and card numbers in sensitive items are hidden. Anything skipped can be kept anyway.")
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Picker("", selection: $filter) {
                ForEach(Self.filters, id: \.0) { f in Text(label(f)).tag(f.0) }
            }.pickerStyle(.segmented).labelsHidden()
            if let e = error { SettingStatus(text: e, kind: .bad) }
            content
            HStack {
                Spacer()
                Button("Clear log", role: .destructive) { confirmClear = true }.buttonStyle(GlassButtonStyle()).disabled((data?.entries.isEmpty ?? true))
            }
        }
        .padding(20)
        .frame(minWidth: 560, idealWidth: 640, minHeight: 460, idealHeight: 560)
        .task(id: filter) { await load() }
        .confirmationDialog("Clear the activity log?", isPresented: $confirmClear) {
            Button("Clear log", role: .destructive) { Task { await clear() } }
        } message: { Text("Only this list is cleared. Your knowledge base and notes stay as they are.") }
    }

    @ViewBuilder private var content: some View {
        if let d = data {
            if d.entries.isEmpty {
                Text(filter == "all" ? "Nothing yet. The list fills in as the next run reads your messages and files." : "Nothing in this group yet.")
                    .foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                List(d.entries) { e in row(e) }.listStyle(.inset).scrollContentBackground(.hidden)
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
        } else if error == nil {
            ProgressView().controlSize(.small).frame(maxWidth: .infinity, maxHeight: .infinity)
        } else { Spacer() }
    }

    private func row(_ e: KActivityEntry) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: symbol(e.status)).foregroundStyle(color(e.status)).frame(width: 18).padding(.top, 2)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(ContactNames.display(e.label, names)).font(.callout.weight(.medium)).lineLimit(1).truncationMode(.middle)
                    Text(e.source).font(.caption2).padding(.horizontal, 6).padding(.vertical, 1)
                        .background(Capsule().fill(Color.secondary.opacity(0.15))).foregroundStyle(.secondary)
                }
                Text(details(e)).font(.caption).foregroundStyle(.secondary)
                Text(e.why).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if let n = e.note { Text("Note: \(n)").font(.caption).foregroundStyle(color("kept")).lineLimit(1) }
                if let u = e.understood, !u.isEmpty {
                    Text("What the model understood: \(u)").font(.caption).foregroundStyle(.primary.opacity(0.85))
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled).padding(.top, 2)
                }
                if e.keep != nil, let eid = e.entryID {
                    Button { Task { await keepAnyway(eid) } } label: {
                        if keeping.contains(eid) { ProgressView().controlSize(.mini) } else { Label("Keep it anyway", systemImage: "arrow.uturn.up") }
                    }.buttonStyle(GlassButtonStyle()).controlSize(.small).disabled(keeping.contains(eid)).padding(.top, 2)
                    .help("Adds the summary above to your knowledge base as a note.")
                }
            }
            Spacer(minLength: 0)
        }.padding(.vertical, 3)
    }

    private func details(_ e: KActivityEntry) -> String {
        var parts: [String] = [statusName(e.status)]
        if let d = e.date, d > 0 { parts.append(Date(timeIntervalSince1970: d).formatted(date: .abbreviated, time: .shortened)) }
        if let m = e.messages { parts.append("\(m) message\(m == 1 ? "" : "s")\(e.group == true ? " in a group" : "")") }
        parts.append("read " + Date(timeIntervalSince1970: e.at).formatted(.relative(presentation: .named)))
        return parts.joined(separator: " · ")
    }

    private func label(_ f: (String, String)) -> String {
        guard f.0 != "all", let n = data?.counts[f.0] else { return f.1 }
        return "\(f.1) \(n)"
    }
    private func statusName(_ s: String) -> String {
        switch s { case "kept": "Kept"; case "sensitive": "Left out (sensitive)"; case "unreadable": "Couldn't read"; default: "Skipped" }
    }
    private func symbol(_ s: String) -> String {
        switch s { case "kept": "checkmark.circle.fill"; case "sensitive": "lock.shield"; case "unreadable": "exclamationmark.triangle"; default: "minus.circle" }
    }
    private func color(_ s: String) -> Color {
        switch s { case "kept": .green; case "sensitive": .orange; case "unreadable": .red; default: .secondary }
    }

    private func load() async {
        guard let c = client else { error = "The local bridge isn't running."; return }
        let q = filter == "all" ? "" : "&status=\(filter)"
        do {
            data = try await c.get("/v1/knowledge/activity?limit=1000\(q)", as: KActivityResponse.self); error = nil
            if let d = data { names = await ContactNames.lookup(d.entries.map(\.label)) }
        }
        catch { self.error = "Couldn't load the log: \(error.localizedDescription)" }
    }

    private func keepAnyway(_ eid: String) async {
        guard let c = client else { return }
        keeping.insert(eid); defer { keeping.remove(eid) }
        do { let _: KAEmpty = try await c.send("POST", "/v1/knowledge/activity/\(eid)/keep"); await load() }
        catch { self.error = "Couldn't keep it: \(error.localizedDescription)" }
    }

    private func clear() async {
        guard let c = client else { return }
        do { let _: KAEmpty = try await c.send("POST", "/v1/knowledge/activity/clear"); await load() }
        catch { self.error = "Couldn't clear the log: \(error.localizedDescription)" }
    }
}

private struct KAEmpty: Decodable {}

/// Phone numbers and emails -> names from the Contacts app, read on this Mac only (asks once). Nothing is stored or sent.
enum ContactNames {
    @MainActor private static var cache: [String: String]?

    nonisolated static func key(_ s: String) -> String? {
        let t = s.trimmingCharacters(in: .whitespaces)
        if t.contains("@") { return t.lowercased() }
        let d = t.filter(\.isNumber)
        guard d.count >= 7, t.allSatisfy({ $0.isNumber || "+-() .".contains($0) }) else { return nil }
        return String(d.suffix(10))
    }

    /// "+16515648150" -> "Mum"; a group "+1651…, +1612…" -> "Mum, Dad". Unknown parts stay as they are.
    static func display(_ label: String, _ names: [String: String]) -> String {
        guard !names.isEmpty else { return label }
        return label.components(separatedBy: ", ").map { p in key(p).flatMap { names[$0] } ?? p }.joined(separator: ", ")
    }

    @MainActor static func lookup(_ labels: [String]) async -> [String: String] {
        guard labels.contains(where: { $0.components(separatedBy: ", ").contains { key($0) != nil } }) else { return [:] }
        if let c = cache { return c }
        if CNContactStore.authorizationStatus(for: .contacts) == .notDetermined {
            _ = try? await CNContactStore().requestAccess(for: .contacts)
        }
        guard CNContactStore.authorizationStatus(for: .contacts) == .authorized else { return [:] }
        let map: [String: String] = await Task.detached(priority: .utility) {
            var m: [String: String] = [:]
            let keys = [CNContactGivenNameKey, CNContactFamilyNameKey, CNContactOrganizationNameKey, CNContactPhoneNumbersKey, CNContactEmailAddressesKey] as [CNKeyDescriptor]
            try? CNContactStore().enumerateContacts(with: CNContactFetchRequest(keysToFetch: keys)) { c, _ in
                let n = [c.givenName, c.familyName].filter { !$0.isEmpty }.joined(separator: " ")
                let name = n.isEmpty ? c.organizationName : n
                guard !name.isEmpty else { return }
                for p in c.phoneNumbers { if let k = key(p.value.stringValue), m[k] == nil { m[k] = name } }
                for e in c.emailAddresses { let k = (e.value as String).lowercased(); if m[k] == nil { m[k] = name } }
            }
            return m
        }.value
        cache = map
        return map
    }
}
