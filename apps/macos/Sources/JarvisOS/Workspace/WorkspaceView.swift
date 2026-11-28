// SPDX-License-Identifier: AGPL-3.0-only
// Workspace features ported from Odysseus (github.com/odysseus-dev/odysseus, AGPL-3.0). See NOTICE.
import SwiftUI
import JarvisCore

/// One Workspace tool (Research, Mail, Calendar, …) as its own screen, opened straight from the sidebar.
/// The tools used to share one crowded tab bar; Group chat moved into Crew.
struct WorkspaceToolScreen<Content: View>: View {
    let section: NavSection
    var showsTitle = true
    private let content: Content
    init(_ section: NavSection, showsTitle: Bool = true, @ViewBuilder content: () -> Content) {
        self.section = section; self.showsTitle = showsTitle; self.content = content()
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if showsTitle {
                Label(section.rawValue, systemImage: section.symbol).font(.largeTitle.bold()).labelStyle(.titleOnly)
                    .padding(.horizontal, 28)
            }
            content.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .padding(.top, 8)
    }
}

/// "endpoint|model" references for every chat model the app found (local first, then cloud).
@MainActor enum ModelRefs {
    static func all(_ app: AppModel) -> [(ref: String, label: String)] {
        app.chatModels.compactMap { m in
            guard let id = m.modelID else { return nil }
            let cloud = CloudEndpoint.providerID(m.endpoint).map { " · \($0)" } ?? ""
            return ("\(m.endpoint)|\(id)", AppModel.shortModelName(id) + cloud)
        }
    }
    static func label(_ ref: String) -> String {
        let parts = ref.split(separator: "|", maxSplits: 1).map(String.init)
        guard parts.count == 2 else { return ref }
        return AppModel.shortModelName(parts[1]) + (CloudEndpoint.providerID(parts[0]).map { " · \($0)" } ?? "")
    }
}

/// A menu that picks one model reference.
struct ModelRefPicker: View {
    @Environment(AppModel.self) private var model
    let title: String
    @Binding var selection: String?
    var body: some View {
        Menu {
            let refs = ModelRefs.all(model)
            if refs.isEmpty { Text("No models detected") }
            ForEach(refs, id: \.ref) { r in
                Button { selection = r.ref } label: {
                    if selection == r.ref { Label(r.label, systemImage: "checkmark") } else { Text(r.label) }
                }
            }
        } label: {
            Label(selection.map(ModelRefs.label) ?? title, systemImage: "cpu").lineLimit(1)
        }
        .menuStyle(.borderlessButton).fixedSize()
    }
}

/// A rounded card used by the workspace panes.
struct WorkspaceCard<Content: View>: View {
    private let content: Content
    init(@ViewBuilder content: () -> Content) { self.content = content() }
    var body: some View {
        content
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .topLeading)
            .background(Color.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(Theme.hairline))
    }
}
