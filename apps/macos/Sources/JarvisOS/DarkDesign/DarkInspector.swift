import SwiftUI
import JarvisCore

/// The right-hand column of the Dark design: this run's steps, pending approvals, and the memories the answer used.
/// (A context meter would go here too, but the app does not keep a token count for the chat, so none is shown.)
struct DarkInspector: View {
    @Environment(AppModel.self) private var model

    private var lastAnswer: ChatMessage? { model.current.messages.last { $0.role == "assistant" } }
    private var steps: [MessageActivity] { (lastAnswer?.activity ?? []).filter { !["memory_used"].contains($0.kind) } }
    private var memories: [String] {
        guard let used = lastAnswer?.activity?.first(where: { $0.kind == "memory_used" })?.detail else { return [] }
        return used.split(separator: "\n").map(String.init).filter { !$0.isEmpty }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                section("This run", trailing: model.isStreaming ? (model.approvals.isEmpty ? "running" : "paused") : (steps.isEmpty ? nil : "done")) {
                    if steps.isEmpty {
                        Text(model.isStreaming ? "Working…" : "No steps yet.").foregroundStyle(DarkPalette.muted)
                    } else {
                        ForEach(steps) { a in
                            HStack(spacing: 8) {
                                DarkDot(color: DarkPalette.dot(forActivity: a.status))
                                Text(a.title).lineLimit(2)
                            }
                        }
                    }
                }
                ForEach(model.approvals) { a in DarkApprovalCard(approval: a) }
                if !memories.isEmpty {
                    section("Memory used", trailing: "\(memories.count)") {
                        ForEach(Array(memories.enumerated()), id: \.offset) { _, m in Text(m).lineLimit(3) }
                    }
                }
            }
            .padding(.top, 58).padding(.horizontal, 16).padding(.bottom, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .scrollIndicators(.hidden)
        .font(.system(size: 12))
        .foregroundStyle(DarkPalette.pillText)
        .animation(Theme.smooth, value: model.approvals.count)
    }

    private func section<C: View>(_ title: String, trailing: String? = nil, @ViewBuilder content: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(title)
                Spacer()
                if let trailing { Text(trailing) }
            }
            .font(.system(size: 11.5, weight: .medium)).foregroundStyle(DarkPalette.muted).padding(.bottom, 2)
            content()
        }
    }
}

/// A pending approval. Approve and Deny call the same action as everywhere else in the app.
struct DarkApprovalCard: View {
    @Environment(AppModel.self) private var model
    let approval: Approval

    private func arg(_ k: String) -> String? { if case .string(let v)? = approval.args[k], !v.isEmpty { return v } else { return nil } }
    private var title: String {
        if approval.tool == "shell" { return "Approve shell command" }
        if approval.tool.hasPrefix("computer") { return arg("goal") != nil ? "Let \(model.assistantName) operate your \(arg("mode") == "desktop" ? "Mac" : "browser")?" : "Approve this step" }
        return "Approve \(approval.tool)"
    }
    private var detail: String {
        if let v = arg("command") ?? arg("goal") ?? arg("do") { return v }
        if !approval.target.isEmpty { return approval.target }
        return approval.args.sorted { $0.key < $1.key }.map { "\($0.key) = \($0.value)" }.joined(separator: "  ·  ")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.system(size: 12, weight: .medium)).foregroundStyle(DarkPalette.approvalTitle)
            if !detail.isEmpty {
                Text(detail).font(.system(size: 11.5, design: .monospaced)).foregroundStyle(DarkPalette.approvalCodeText).lineLimit(6).textSelection(.enabled)
                    .padding(.horizontal, 6).padding(.vertical, 3)
                    .background(DarkPalette.approvalCode, in: RoundedRectangle(cornerRadius: 5))
            }
            if !approval.flags.isEmpty {
                Text(approval.flags.joined(separator: " · ")).font(.system(size: 11)).foregroundStyle(DarkPalette.waitingText)
            }
            HStack(spacing: 6) {
                Button { Task { await model.resolve(approval.id, approve: true) } } label: {
                    Text("Approve").font(.system(size: 12, weight: .medium)).foregroundStyle(DarkPalette.window)
                        .padding(.horizontal, 12).padding(.vertical, 3).background(DarkPalette.text, in: RoundedRectangle(cornerRadius: 6))
                }.buttonStyle(.plain).help("Allow this one action")
                Button { Task { await model.resolve(approval.id, approve: false) } } label: {
                    Text("Deny").font(.system(size: 12)).foregroundStyle(DarkPalette.codeText)
                        .padding(.horizontal, 12).padding(.vertical, 3).background(DarkPalette.button, in: RoundedRectangle(cornerRadius: 6))
                }.buttonStyle(.plain)
            }
            .padding(.top, 2)
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DarkPalette.approvalFill, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(DarkPalette.approvalBorder))
    }
}
