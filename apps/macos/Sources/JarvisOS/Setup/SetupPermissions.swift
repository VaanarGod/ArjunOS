import SwiftUI
import AppKit
import AVFoundation
import Speech
import EventKit
import UserNotifications
import JarvisCore

/// The macOS permissions ArjunOS can use. Every one is optional; the status shown is always what macOS reports (or "Can't check").
struct PermissionItem: Identifiable, Equatable {
    enum Kind: String, CaseIterable, Identifiable {
        case microphone, speech, notifications, localNetwork, calendars, reminders, accessibility, screenRecording, fullDisk
        var id: String { rawValue }
    }
    enum Status { case granted, denied, notAsked, unknown }
    let kind: Kind
    var status: Status = .unknown
    var id: String { kind.rawValue }
}

extension PermissionItem.Kind {
    var title: String {
        switch self {
        case .microphone: "Microphone"; case .speech: "Speech recognition"; case .calendars: "Calendars"; case .reminders: "Reminders"
        case .notifications: "Notifications"; case .localNetwork: "Local network"; case .accessibility: "Accessibility"
        case .screenRecording: "Screen Recording"; case .fullDisk: "Full Disk Access"
        }
    }
    var why: String {
        switch self {
        case .microphone: "Push-to-talk and the wake phrase. Only while you are talking."
        case .speech: "Turns speech into text on this Mac when no local speech model is installed."
        case .calendars: "Your week in Workspace → Calendar."
        case .reminders: "Your to-dos in Workspace → Calendar."
        case .notifications: "Reminders, the daily brief and finished answers."
        case .localNetwork: "Lets the iPhone app reach this Mac over Wi-Fi. Not needed for anything else."
        case .accessibility: "Computer use: lets the assistant click and type for you, one approved step at a time."
        case .screenRecording: "Computer use: lets the assistant see the screen it is working on."
        case .fullDisk: "Knowledge sources: reading Messages and Mail you choose to include."
        }
    }
    var symbol: String {
        switch self {
        case .microphone: "mic.fill"; case .speech: "waveform"; case .calendars: "calendar"; case .reminders: "checklist"
        case .notifications: "bell.badge.fill"; case .localNetwork: "wifi"; case .accessibility: "accessibility"
        case .screenRecording: "rectangle.dashed.badge.record"; case .fullDisk: "internaldrive.fill"
        }
    }
    var tint: Color {
        switch self {
        case .microphone: .red; case .speech: .purple; case .calendars: .orange; case .reminders: .blue
        case .notifications: .pink; case .localNetwork: .cyan; case .accessibility: .indigo; case .screenRecording: .teal; case .fullDisk: .gray
        }
    }
    /// Some permissions can only be switched on in System Settings; the button opens the right page.
    var settingsURL: URL? {
        if self == .notifications { return URL(string: "x-apple.systempreferences:com.apple.preference.notifications") }
        let anchor = switch self {
        case .accessibility: "Privacy_Accessibility"; case .screenRecording: "Privacy_ScreenCapture"; case .fullDisk: "Privacy_AllFiles"
        case .microphone: "Privacy_Microphone"; case .speech: "Privacy_SpeechRecognition"; case .calendars: "Privacy_Calendars"
        case .reminders: "Privacy_Reminders"; case .localNetwork: "Privacy_LocalNetwork"; case .notifications: "" }
        return URL(string: "x-apple.systempreferences:com.apple.preference.security?\(anchor)")
    }
    /// Notifications and local network answer asynchronously (see `refresh`).
    var isAsync: Bool { self == .notifications || self == .localNetwork }

    func currentStatus() -> PermissionItem.Status {
        switch self {
        case .microphone:
            switch AVCaptureDevice.authorizationStatus(for: .audio) { case .authorized: .granted; case .denied, .restricted: .denied; default: .notAsked }
        case .speech:
            switch SFSpeechRecognizer.authorizationStatus() { case .authorized: .granted; case .denied, .restricted: .denied; default: .notAsked }
        case .calendars: Self.ek(.event)
        case .reminders: Self.ek(.reminder)
        case .notifications, .localNetwork: .unknown
        case .accessibility: AXIsProcessTrusted() ? .granted : .notAsked
        case .screenRecording: CGPreflightScreenCaptureAccess() ? .granted : .notAsked
        case .fullDisk:
            FileManager.default.isReadableFile(atPath: NSHomeDirectory() + "/Library/Messages/chat.db") ? .granted : .unknown
        }
    }

    /// The asynchronous answer for notifications and local network (the others return `currentStatus()`).
    @MainActor func refreshedStatus() async -> PermissionItem.Status {
        switch self {
        case .notifications:
            guard Bundle.main.bundleIdentifier != nil else { return .unknown }
            return switch await UNUserNotificationCenter.current().notificationSettings().authorizationStatus {
            case .authorized, .provisional, .ephemeral: .granted
            case .denied: .denied
            default: .notAsked }
        case .localNetwork:
            guard LocalNetworkProbe.asked else { return .notAsked }
            return switch await LocalNetworkProbe.check() { case true?: .granted; case false?: .denied; case nil: .unknown }
        default: return currentStatus()
        }
    }

    private static func ek(_ type: EKEntityType) -> PermissionItem.Status {
        switch EKEventStore.authorizationStatus(for: type) {
        case .fullAccess: .granted
        case .denied, .restricted, .writeOnly: .denied
        default: .notAsked
        }
    }

    /// Asks macOS. Where macOS only allows it from System Settings (or it was refused before), opens that page instead.
    @MainActor func request(current: PermissionItem.Status) async {
        if current == .denied { if let u = settingsURL { NSWorkspace.shared.open(u) }; return }
        switch self {
        case .microphone: _ = await AVCaptureDevice.requestAccess(for: .audio)
        case .speech: _ = await withCheckedContinuation { c in SFSpeechRecognizer.requestAuthorization { c.resume(returning: $0) } }
        case .calendars: _ = try? await EKEventStore().requestFullAccessToEvents()
        case .reminders: _ = try? await EKEventStore().requestFullAccessToReminders()
        case .notifications:
            guard Bundle.main.bundleIdentifier != nil else { return }
            _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
        case .localNetwork: _ = await LocalNetworkProbe.check(wait: 1)            // the first browse makes macOS ask
        case .accessibility: DesktopDriver.promptAccessibility()
        case .screenRecording: if !CGRequestScreenCaptureAccess(), let u = settingsURL { NSWorkspace.shared.open(u) }
        case .fullDisk: if let u = settingsURL { NSWorkspace.shared.open(u) }
        }
    }
}
