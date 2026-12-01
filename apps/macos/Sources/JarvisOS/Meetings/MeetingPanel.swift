// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import SwiftUI

/// The small card in the top-right corner: "Meeting detected → Transcribe?", then the recording bar, then "Saved".
/// It never takes focus from the call.
@MainActor
final class MeetingPanel {
    private weak var controller: MeetingController?
    private var panel: NSPanel?

    init(controller: MeetingController) { self.controller = controller }

    func show() {
        guard let controller else { return }
        let p = panel ?? make(controller)
        panel = p
        if let s = NSScreen.main?.visibleFrame {
            p.setFrameTopLeftPoint(NSPoint(x: s.maxX - p.frame.width - 16, y: s.maxY - 12))
        }
        p.orderFrontRegardless()
    }

    func hide() { panel?.orderOut(nil) }

    private func make(_ controller: MeetingController) -> NSPanel {
        let p = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 340, height: 120), styleMask: [.nonactivatingPanel, .borderless, .fullSizeContentView],
                        backing: .buffered, defer: true)
        p.isFloatingPanel = true; p.level = .statusBar; p.hidesOnDeactivate = false
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.backgroundColor = .clear; p.isOpaque = false; p.hasShadow = true; p.isMovableByWindowBackground = true
        let host = NSHostingView(rootView: MeetingCard().environment(controller))
        host.sizingOptions = [.preferredContentSize]
        p.contentView = host
        return p
    }
}

struct MeetingCard: View {
    @Environment(MeetingController.self) private var mc

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            switch mc.phase {
            case .asking(let app):
                Label(app == "Slack" ? "Huddle detected" : "Meeting detected", systemImage: "waveform.badge.mic").font(.headline)
                Text("You're on a call in \(app). Transcribe it on this Mac and write notes when it ends?").font(.callout).foregroundStyle(.secondary)
                Text("Let the others know you're taking notes.").font(.caption).foregroundStyle(.tertiary)
                HStack {
                    Button("Not now") { mc.dismiss() }.buttonStyle(GlassButtonStyle())
                    Spacer()
                    Button("Transcribe") { Task { await mc.start(app: app) } }.buttonStyle(GlassButtonStyle(prominent: true)).keyboardShortcut(.defaultAction)
                }
            case .recording(let app, _, let since):
                HStack(spacing: 8) {
                    Circle().fill(.red).frame(width: 9, height: 9)
                    TimelineView(.periodic(from: since, by: 1)) { ctx in
                        Text("Transcribing \(app == "Meeting" ? "meeting" : app) · \(Self.clock(ctx.date.timeIntervalSince(since)))").font(.headline).monospacedDigit()
                    }
                    Spacer()
                    Button("Stop") { Task { await mc.stop() } }.buttonStyle(GlassButtonStyle(prominent: true))
                }
                if !mc.othersCaptured {
                    Text("Only your microphone is recorded. To hear the others too, allow ArjunOS in System Settings → Privacy & Security → Screen & System Audio Recording.")
                        .font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
                }
                if let e = mc.error { Text(e).font(.caption).foregroundStyle(.orange) }
            case .saved(let id, let title):
                Label("Saved: \(title)", systemImage: "checkmark.circle").font(.headline)
                Text("Writing the transcript and notes on this Mac. They'll be in Work → Meetings.").font(.callout).foregroundStyle(.secondary)
                HStack { Spacer(); Button("Open") { mc.openMeetings(select: id) }.buttonStyle(GlassButtonStyle()) }
            case .failed(let why):
                Label("Couldn't record the meeting", systemImage: "exclamationmark.triangle").font(.headline)
                Text(why).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                HStack { Spacer(); Button("Close") { mc.dismiss() }.buttonStyle(GlassButtonStyle()) }
            case .idle:
                EmptyView()
            }
        }
        .padding(14)
        .frame(width: 340, alignment: .leading)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }

    static func clock(_ t: TimeInterval) -> String {
        let s = max(0, Int(t)); return s >= 3600 ? String(format: "%d:%02d:%02d", s / 3600, s % 3600 / 60, s % 60) : String(format: "%d:%02d", s / 60, s % 60)
    }
}
