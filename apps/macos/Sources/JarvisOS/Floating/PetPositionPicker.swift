import SwiftUI
import JarvisCore

/// Settings → Floating assistant → Position. A small picture of the screen: click a corner (or anywhere) to put the pet there.
/// Replaces the row of five tiny buttons whose labels wrapped mid-word.
struct PetPositionPicker: View {
    let controller: FloatingAssistantController
    private let screenSize = CGSize(width: 232, height: 146)

    var body: some View {
        let anchor = controller.settings.petAnchor
        let current = PetCorner.allCases.first { Self.isAt($0, anchor) }
        HStack(alignment: .center, spacing: 20) {
            miniScreen(anchor: anchor, current: current)
            VStack(alignment: .leading, spacing: 6) {
                Text("Position").font(.callout.weight(.medium))
                Text(current?.title ?? "Custom spot")
                    .font(.title3.weight(.semibold)).contentTransition(.opacity)
                Text("Click a corner or any spot on the screen picture. You can also drag the pet itself, and right-click it for more options.")
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Button { controller.resetPetPosition() } label: { Label("Reset to bottom right", systemImage: "arrow.uturn.backward") }
                    .buttonStyle(GlassButtonStyle()).controlSize(.small)
                    .disabled(anchor == .default)
                    .padding(.top, 2)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .animation(Theme.snappy, value: anchor)
    }

    private func miniScreen(anchor: PetAnchor, current: PetCorner?) -> some View {
        let w = screenSize.width, h = screenSize.height
        let menuBar: CGFloat = 9, dock: CGFloat = 14, inset: CGFloat = 16
        // Usable area inside the picture (below the menu bar, above the dock), matching how the pet's fractions are stored.
        let usable = CGRect(x: inset, y: menuBar + inset * 0.7, width: w - inset * 2, height: h - menuBar - dock - inset * 1.4)
        func point(fx: Double, fy: Double) -> CGPoint { CGPoint(x: usable.minX + usable.width * fx, y: usable.maxY - usable.height * fy) }

        return ZStack(alignment: .topLeading) {
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .fill(LinearGradient(colors: [Theme.accent.opacity(0.22), Color.purple.opacity(0.14)], startPoint: .topLeading, endPoint: .bottomTrailing))
            Rectangle().fill(Color.white.opacity(0.10)).frame(height: menuBar)                                      // menu bar
            Capsule().fill(Color.white.opacity(0.14)).frame(width: w * 0.42, height: 7)                                // dock
                .position(x: w / 2, y: h - dock / 2 - 1)
            // Click anywhere to place the pet there.
            Color.clear.contentShape(Rectangle())
                .onTapGesture { p in
                    controller.movePet(fx: Double((p.x - usable.minX) / usable.width), fy: Double((usable.maxY - p.y) / usable.height))
                }
            ForEach(PetCorner.allCases) { corner in
                let f = corner.fractions
                Button { controller.movePet(to: corner) } label: {
                    ZStack {
                        Circle().fill(current == corner ? Theme.accent : Color.white.opacity(0.10))
                        Circle().strokeBorder(Color.white.opacity(current == corner ? 0.9 : 0.28), style: StrokeStyle(lineWidth: 1, dash: current == corner ? [] : [3, 2]))
                        if current == corner { Image(systemName: "pawprint.fill").font(.system(size: 11, weight: .bold)).foregroundStyle(.white) }
                    }
                    .frame(width: 26, height: 26).contentShape(Circle())
                }
                .buttonStyle(.plain)
                .help(corner.title).accessibilityLabel(corner.title)
                .accessibilityAddTraits(current == corner ? .isSelected : [])
                .position(point(fx: f.fx, fy: f.fy))
            }
            if current == nil {                                                                               // a dragged, non-corner spot
                ZStack {
                    Circle().fill(Theme.accent)
                    Image(systemName: "pawprint.fill").font(.system(size: 11, weight: .bold)).foregroundStyle(.white)
                }
                .frame(width: 26, height: 26).shadow(color: Theme.accent.opacity(0.5), radius: 6)
                .position(point(fx: anchor.fx, fy: anchor.fy))
                .allowsHitTesting(false)
                .accessibilityLabel("Pet's current spot")
            }
        }
        .frame(width: w, height: h)
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Color.white.opacity(0.16), lineWidth: 1))
    }

    private static func isAt(_ corner: PetCorner, _ a: PetAnchor) -> Bool {
        let f = corner.fractions
        return abs(f.fx - a.fx) < 0.02 && abs(f.fy - a.fy) < 0.02
    }
}
