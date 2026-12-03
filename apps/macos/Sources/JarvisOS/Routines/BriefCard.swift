import SwiftUI
import JarvisCore

/// One delivered routine message in Tasks → Routines → Recent. Plain native text (no web view per card, which made the page
/// slow with many briefs); long briefs show their first lines until opened.
struct BriefCard: View {
    let n: RoutineNotification
    @State private var open = false
    private static let previewLines = 6

    var body: some View {
        let lines = n.body.split(separator: "\n", omittingEmptySubsequences: false)
        let long = lines.count > Self.previewLines + 2
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(n.title).font(.subheadline.bold())
                Spacer()
                Text(Date(timeIntervalSince1970: n.created).formatted(date: .abbreviated, time: .shortened)).font(.caption).foregroundStyle(.secondary)
            }
            Text(open || !long ? n.body : lines.prefix(Self.previewLines).joined(separator: "\n"))
                .font(.callout).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            if long {
                Button(open ? "Show less" : "Show all") { open.toggle() }.buttonStyle(.link).font(.caption)
            }
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .liquidGlass(in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }
}
