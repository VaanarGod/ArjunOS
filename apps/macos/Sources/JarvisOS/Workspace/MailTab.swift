// SPDX-License-Identifier: AGPL-3.0-only
// Port of Odysseus's email panel (static/js/email: inbox with urgency triage, read, summarize, AI reply, drafts, send). See NOTICE.
import SwiftUI
import JarvisCore

@MainActor @Observable
final class MailModel {
    var account: MailAccount?
    var messages: [MailSummary] = []
    var selected: MailMessage?
    var selectedUID: String?
    var summary: String?
    var modelRef: String?
    var hint = ""
    var busy: String?
    var error: String?
    var notice: String?
    var urgentOnly = false
    var showRemote = false          // remote images/styles of the open email, off until asked for
    // composer
    var composing = false
    var to = ""
    var cc = ""
    var subject = ""
    var body = ""
    var inReplyTo = ""
    var references = ""

    var shown: [MailSummary] { urgentOnly ? messages.filter { ($0.triage?.score ?? 0) >= 2 } : messages }

    private func run(_ label: String, _ app: AppModel, _ work: @escaping @MainActor (BridgeClient) async throws -> Void) {
        guard let c = app.bridge else { return }
        busy = label; error = nil; notice = nil
        Task { defer { self.busy = nil }
            do { try await work(c) } catch { self.error = error.localizedDescription }
        }
    }

    func load(_ app: AppModel) async {
        guard let c = app.bridge else { return }
        do {
            account = try await c.mailAccount()
            if account?.configured == true { refresh(app, fresh: false) }
        } catch { self.error = error.localizedDescription }
    }

    func refresh(_ app: AppModel, fresh: Bool = true) { run("Checking mail…", app) { c in self.messages = try await c.mailMessages(fresh: fresh) } }

    func triage(_ app: AppModel) {
        let m = modelRef
        run(m == nil ? "Sorting with rules…" : "Sorting your inbox…", app) { c in
            let r = try await c.triageMail(model: m)
            for i in self.messages.indices { if let v = r.verdicts[self.messages[i].uid] { self.messages[i].triage = v } }
            if !r.failed.isEmpty { self.notice = "\(r.failed.count) emails couldn't be sorted by the model; they'll be tried again next time." }
        }
    }

    func open(_ app: AppModel, _ uid: String) {
        selectedUID = uid; summary = nil; composing = false; showRemote = false
        run("Opening…", app) { c in
            let m = try await c.mailMessage(uid)
            guard self.selectedUID == uid else { return }
            self.selected = m
            if let i = self.messages.firstIndex(where: { $0.uid == uid }), self.messages[i].unread {
                try? await c.setMailFlag(uid, flag: "seen", on: true); self.messages[i].unread = false
            }
        }
    }

    func summarize(_ app: AppModel) {
        guard let uid = selectedUID, let m = modelRef ?? ModelRefs.all(app).first?.ref else { error = "Pick a model first."; return }
        run("Summarizing…", app) { c in self.summary = try await c.summarizeMail(uid, model: m) }
    }

    func draftReply(_ app: AppModel) {
        guard let uid = selectedUID, let m = modelRef ?? ModelRefs.all(app).first?.ref else { error = "Pick a model first."; return }
        let h = hint
        run("Writing a reply…", app) { c in
            let d = try await c.draftMailReply(uid, model: m, hint: h)
            self.to = d.to; self.cc = ""; self.subject = d.subject; self.body = d.body; self.inReplyTo = d.inReplyTo; self.references = d.references
            self.composing = true
        }
    }

    func newEmail() { to = ""; cc = ""; subject = ""; body = ""; inReplyTo = ""; references = ""; composing = true }

    private var compose: BridgeClient.MailCompose { .init(to: to, cc: cc, subject: subject, body: body, inReplyTo: inReplyTo, references: references) }

    func saveDraft(_ app: AppModel) {
        let m = compose
        run("Saving draft…", app) { c in let f = try await c.saveMailDraft(m); self.notice = "Saved to \(f)." }
    }

    /// Only called from the confirmation dialog after the user pressed Send.
    func send(_ app: AppModel) {
        let m = compose
        run("Sending…", app) { c in
            let r = try await c.sendMail(m)
            self.composing = false; self.notice = "Sent to " + r.recipients.joined(separator: ", ") + "."
        }
    }

    func forget(_ app: AppModel) {
        run("Removing account…", app) { c in
            try await c.forgetMailAccount(); self.account = try await c.mailAccount(); self.messages = []; self.selected = nil; self.selectedUID = nil
        }
    }
}

struct MailTab: View {
    @Environment(AppModel.self) private var model
    @State private var mm = MailModel()
    @State private var showAccount = false
    @State private var confirmSend = false

    var body: some View {
        @Bindable var m = mm
        VStack(alignment: .leading, spacing: 12) {
            if model.offlineMode { SettingStatus(text: "Offline mode is on, so email is turned off.", kind: .warning) }
            if let acc = mm.account, !acc.configured {
                WorkspaceCard { MailAccountForm(mm: mm, account: acc) }
            } else if mm.account != nil {
                toolbar
                if let e = mm.error { SettingStatus(text: e, kind: .bad) }
                if let n = mm.notice { SettingStatus(text: n, kind: .good) }
                HStack(alignment: .top, spacing: 12) {
                    inbox.frame(width: 320)
                    detail.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                }
            } else if let e = mm.error { SettingStatus(text: e, kind: .bad) }
        }
        .padding(.horizontal, 28).padding(.bottom, 20)
        .task { await mm.load(model) }
        .sheet(isPresented: $showAccount) {
            VStack(alignment: .leading, spacing: 12) {
                if let acc = mm.account { MailAccountForm(mm: mm, account: acc) { showAccount = false } }
                HStack { Button("Remove account", role: .destructive) { mm.forget(model); showAccount = false }; Spacer(); Button("Close") { showAccount = false } }
            }.padding(20).frame(width: 520)
        }
        .confirmationDialog("Send this email?", isPresented: $confirmSend) {
            Button("Send to \(mm.to)") { mm.send(model) }
            Button("Cancel", role: .cancel) {}
        } message: { Text("It goes out from \(mm.account?.fromAddress ?? mm.account?.username ?? "your account") right away.") }
    }

    private var toolbar: some View {
        @Bindable var m = mm
        return HStack(spacing: 8) {
            Button { mm.refresh(model) } label: { Label("Refresh", systemImage: "arrow.clockwise") }.buttonStyle(GlassButtonStyle())
            Button { mm.triage(model) } label: { Label("Sort by urgency", systemImage: "flag.2.crossed") }.buttonStyle(GlassButtonStyle())
                .help("Rules sort the obvious mail; the model you pick reads only the ambiguous ones.")
            Toggle("Needs a reply", isOn: $m.urgentOnly).toggleStyle(.switch).controlSize(.small)
            Spacer()
            if let b = mm.busy { ProgressView().controlSize(.small); Text(b).foregroundStyle(.secondary) }
            ModelRefPicker(title: "Model", selection: $m.modelRef)
            Button { mm.newEmail() } label: { Label("New", systemImage: "square.and.pencil") }.buttonStyle(GlassButtonStyle(prominent: true))
            Button { showAccount = true } label: { Image(systemName: "gearshape") }.buttonStyle(GlassButtonStyle()).help("Mail account")
        }
    }

    private var inbox: some View {
        WorkspaceCard {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 4) {
                    if mm.shown.isEmpty { Text(mm.urgentOnly ? "Nothing needs a reply." : "No mail.").foregroundStyle(.secondary) }
                    ForEach(mm.shown) { s in
                        Button { mm.open(model, s.uid) } label: {
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(spacing: 6) {
                                    if s.unread { Circle().fill(Theme.accent).frame(width: 7, height: 7) }
                                    Text(s.fromName.flatMap { $0.isEmpty ? nil : $0 } ?? Self.sender(s.from)).font(.callout.weight(s.unread ? .semibold : .regular)).lineLimit(1)
                                    Spacer()
                                    if s.hasAttachments == true { Image(systemName: "paperclip").font(.caption2).foregroundStyle(.secondary) }
                                    if let t = s.triage { TriageBadge(t: t) }
                                    Text(Self.shortDate(s.date)).font(.caption2).foregroundStyle(.secondary)
                                }
                                Text(s.subject).font(.callout.weight(s.unread ? .medium : .regular)).lineLimit(1)
                                Text(s.snippet).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                            }
                            .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                            .background(mm.selectedUID == s.uid ? Theme.accent.opacity(0.18) : .clear, in: RoundedRectangle(cornerRadius: 8))
                        }.buttonStyle(.plain)
                    }
                }
            }
        }
    }

    @ViewBuilder private var detail: some View {
        if mm.composing { composer }
        else if let msg = mm.selected {
            @Bindable var m = mm
            WorkspaceCard {
                VStack(alignment: .leading, spacing: 10) {
                    Text(msg.subject).font(.title3.weight(.semibold)).textSelection(.enabled)
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(msg.fromName.flatMap { $0.isEmpty ? nil : $0 } ?? Self.sender(msg.from)).font(.callout.weight(.semibold))
                        if let e = msg.fromEmail, !e.isEmpty { Text("<\(e)>").font(.caption).foregroundStyle(.secondary) }
                        Spacer()
                        Text(Self.longDate(msg.date)).font(.caption).foregroundStyle(.secondary)
                    }.textSelection(.enabled)
                    if let to = msg.to, !to.isEmpty { Text("To \(to)" + ((msg.cc ?? "").isEmpty ? "" : ", cc \(msg.cc ?? "")")).font(.caption).foregroundStyle(.secondary).lineLimit(2) }
                    HStack(spacing: 8) {
                        Button("Summarize") { mm.summarize(model) }.buttonStyle(GlassButtonStyle())
                        TextField("What should the reply say? (optional)", text: $m.hint).textFieldStyle(.plain).glassField()
                        Button("Draft reply") { mm.draftReply(model) }.buttonStyle(GlassButtonStyle(prominent: true))
                    }
                    if let s = mm.summary { WorkspaceCard { RichText(key: "mail-sum-\(msg.uid)", markdown: s) } }
                    if let html = msg.html, !html.isEmpty {
                        if msg.remoteContent == true && !mm.showRemote {
                            HStack(spacing: 8) {
                                Image(systemName: "photo").foregroundStyle(.secondary)
                                Text("Images from the sender's servers are hidden, so they can't tell you opened this.").font(.caption).foregroundStyle(.secondary)
                                Spacer()
                                Button("Show images") { mm.showRemote = true }.buttonStyle(GlassButtonStyle())
                            }
                        }
                        MailHTMLView(html: html, allowRemote: mm.showRemote)
                            .frame(maxWidth: .infinity, minHeight: 240, maxHeight: .infinity)
                            .clipShape(RoundedRectangle(cornerRadius: 8))
                        attachmentList(msg)
                    } else {
                        ScrollView {
                            Text(msg.body).font(.body).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                            attachmentList(msg)
                        }
                    }
                }
            }
        } else {
            WorkspaceCard { Text("Pick an email. Summaries and reply drafts use the model you choose; with a hosted model this only works if you allowed sharing personal context. Nothing is ever sent without you pressing Send.").foregroundStyle(.secondary) }
        }
    }

    private var composer: some View {
        @Bindable var m = mm
        return WorkspaceCard {
            VStack(alignment: .leading, spacing: 8) {
                TextField("To", text: $m.to).textFieldStyle(.plain).glassField()
                TextField("Cc", text: $m.cc).textFieldStyle(.plain).glassField()
                TextField("Subject", text: $m.subject).textFieldStyle(.plain).glassField()
                TextEditor(text: $m.body).glassEditor(minHeight: 260)
                HStack {
                    Button("Discard") { mm.composing = false }.buttonStyle(GlassButtonStyle())
                    Spacer()
                    Button("Save draft") { mm.saveDraft(model) }.buttonStyle(GlassButtonStyle())
                    Button("Send…") { confirmSend = true }.buttonStyle(GlassButtonStyle(prominent: true))
                        .disabled(mm.to.trimmingCharacters(in: .whitespaces).count < 3 || model.offlineMode)
                }
            }
        }
    }

    @ViewBuilder private func attachmentList(_ msg: MailMessage) -> some View {
        if !msg.attachments.isEmpty {
            VStack(alignment: .leading) { ForEach(msg.attachments, id: \.self) { a in Label("\(a.name) · \(ByteCountFormatter.string(fromByteCount: Int64(a.size), countStyle: .file))", systemImage: "paperclip").font(.caption) } }
                .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8)
        }
    }

    private static let iso: ISO8601DateFormatter = { let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime]; return f }()
    static func date(_ s: String?) -> Date? { s.flatMap { $0.isEmpty ? nil : iso.date(from: $0) } }
    /// Gmail style: time today, "Nov 24" this year, "11/24/25" before that.
    static func shortDate(_ s: String?) -> String {
        guard let d = date(s) else { return "" }
        let cal = Calendar.current
        if cal.isDateInToday(d) { return d.formatted(date: .omitted, time: .shortened) }
        if cal.component(.year, from: d) == cal.component(.year, from: Date()) { return d.formatted(.dateTime.month(.abbreviated).day()) }
        return d.formatted(date: .numeric, time: .omitted)
    }
    static func longDate(_ s: String?) -> String { date(s).map { $0.formatted(date: .abbreviated, time: .shortened) } ?? "" }

    static func sender(_ from: String) -> String {
        guard let lt = from.firstIndex(of: "<") else { return from }
        let name = from[..<lt].trimmingCharacters(in: .whitespaces).trimmingCharacters(in: CharacterSet(charactersIn: "\""))
        return name.isEmpty ? from : name
    }
}

private struct TriageBadge: View {
    let t: MailTriage
    var body: some View {
        let color: Color = t.spam ? .gray : [Color.gray, .blue, .orange, .red][max(0, min(3, t.score))]
        Text(t.spam ? "Junk" : t.label).font(.caption2.weight(.semibold))
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(color.opacity(0.2), in: Capsule()).foregroundStyle(color)
            .help(t.reason + (t.tags.isEmpty ? "" : " · " + t.tags.joined(separator: ", ")))
    }
}

/// IMAP and SMTP settings. The password goes straight to the bridge, which keeps it only in the Keychain.
struct MailAccountForm: View {
    @Environment(AppModel.self) private var model
    let mm: MailModel
    var done: (() -> Void)? = nil
    @State private var imapHost = ""
    @State private var smtpHost = ""
    @State private var username = ""
    @State private var fromAddress = ""
    @State private var displayName = ""
    @State private var password = ""
    @State private var imapPort = 993
    @State private var smtpPort = 465
    @State private var security = "ssl"
    @State private var status: String?
    @State private var ok = false

    init(mm: MailModel, account: MailAccount, done: (() -> Void)? = nil) {
        self.mm = mm; self.done = done
        _imapHost = State(initialValue: account.imapHost ?? ""); _smtpHost = State(initialValue: account.smtpHost ?? "")
        _username = State(initialValue: account.username ?? ""); _fromAddress = State(initialValue: account.fromAddress ?? "")
        _displayName = State(initialValue: account.displayName ?? ""); _imapPort = State(initialValue: account.imapPort ?? 993)
        _smtpPort = State(initialValue: account.smtpPort ?? 465); _security = State(initialValue: account.smtpSecurity ?? "ssl")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Mail account").font(.headline)
            Text("Works with any IMAP account. For Gmail, iCloud or Outlook, use an app password. Connections are always encrypted, and servers on your local network are refused.")
                .font(.caption).foregroundStyle(.secondary)
            Grid(alignment: .leading, horizontalSpacing: 8, verticalSpacing: 6) {
                GridRow { Text("Email"); TextField("you@example.com", text: $username).textFieldStyle(.plain).glassField() }
                GridRow { Text("Password"); SecureField(mm.account?.configured == true ? "Saved in Keychain" : "App password", text: $password).textFieldStyle(.plain).glassField() }
                GridRow { Text("IMAP server"); HStack { TextField("imap.example.com", text: $imapHost).textFieldStyle(.plain).glassField(); TextField("", value: $imapPort, format: .number.grouping(.never)).frame(width: 70).textFieldStyle(.plain).glassField() } }
                GridRow { Text("SMTP server"); HStack { TextField("smtp.example.com", text: $smtpHost).textFieldStyle(.plain).glassField(); TextField("", value: $smtpPort, format: .number.grouping(.never)).frame(width: 70).textFieldStyle(.plain).glassField()
                    Picker("", selection: $security) { Text("SSL").tag("ssl"); Text("STARTTLS").tag("starttls") }.labelsHidden().frame(width: 110) } }
                GridRow { Text("Name"); TextField("Shown to recipients", text: $displayName).textFieldStyle(.plain).glassField() }
                GridRow { Text("From"); TextField("Same as email", text: $fromAddress).textFieldStyle(.plain).glassField() }
            }
            HStack {
                Button("Fill in for \(Self.provider(username)?.name ?? "my provider")") { fill() }.buttonStyle(GlassButtonStyle()).disabled(Self.provider(username) == nil)
                Spacer()
                if let s = status { SettingStatus(text: s, kind: ok ? .good : .bad) }
                Button("Save and test") { save() }.buttonStyle(GlassButtonStyle(prominent: true))
                    .disabled(username.isEmpty || imapHost.isEmpty || smtpHost.isEmpty || model.offlineMode)
            }
        }
    }

    static func provider(_ email: String) -> (name: String, imap: String, smtp: String)? {
        switch email.split(separator: "@").last.map({ $0.lowercased() }) {
        case "gmail.com", "googlemail.com": ("Gmail", "imap.gmail.com", "smtp.gmail.com")
        case "icloud.com", "me.com", "mac.com": ("iCloud", "imap.mail.me.com", "smtp.mail.me.com")
        case "outlook.com", "hotmail.com", "live.com": ("Outlook", "outlook.office365.com", "smtp-mail.outlook.com")
        case "yahoo.com": ("Yahoo", "imap.mail.yahoo.com", "smtp.mail.yahoo.com")
        case "fastmail.com": ("Fastmail", "imap.fastmail.com", "smtp.fastmail.com")
        default: nil
        }
    }

    private func fill() {
        guard let p = Self.provider(username) else { return }
        imapHost = p.imap; smtpHost = p.smtp; imapPort = 993
        if p.name == "iCloud" || p.name == "Outlook" { smtpPort = 587; security = "starttls" } else { smtpPort = 465; security = "ssl" }
    }

    private func save() {
        guard let c = model.bridge else { return }
        let body = BridgeClient.MailAccountBody(imapHost: imapHost.trimmingCharacters(in: .whitespaces), imapPort: imapPort,
                                                smtpHost: smtpHost.trimmingCharacters(in: .whitespaces), smtpPort: smtpPort, smtpSecurity: security,
                                                username: username, fromAddress: fromAddress, displayName: displayName, password: password.isEmpty ? nil : password)
        status = "Connecting…"; ok = true
        Task {
            do {
                mm.account = try await c.saveMailAccount(body); password = ""
                let t = try await c.testMailAccount()
                status = "Connected · \(t.messages) messages in Inbox"; ok = true
                mm.refresh(model); done?()
            } catch { status = error.localizedDescription; ok = false }
        }
    }
}
