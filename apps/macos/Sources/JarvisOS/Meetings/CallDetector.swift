// SPDX-License-Identifier: MIT
// Copied/adapted from Atticus (SaarthurR/atticus-mac, MIT) Atticus.swift: `callApps`, `callAppsOnMic`, `audioProp` and the
// "a call app holding the mic for 3 s" rule in `checkMic`. Changed for ArjunOS: event-driven (a Core Audio listener on the default
// input device wakes a 1 s check only while the mic is in use, instead of a timer that always runs), a fallback for macOS 14.0–14.1,
// and ArjunOS's own bundle never counts. See NOTICE and LICENSES/MIT-Atticus.txt.
import AppKit
import CoreAudio

/// Tells which call apps (Zoom, Teams, a browser with Google Meet, …) are using the microphone right now.
@MainActor
final class CallDetector {
    /// Bundle-id prefixes of apps that hold calls. Browser helper processes share the browser's prefix.
    nonisolated static let callApps: [(prefix: String, name: String)] = [
        ("us.zoom.xos", "Zoom"), ("com.microsoft.teams", "Teams"), ("com.apple.FaceTime", "FaceTime"), ("com.tinyspeck.slackmacgap", "Slack"),
        ("net.whatsapp.WhatsApp", "WhatsApp"), ("com.hnc.Discord", "Discord"), ("com.cisco.webex", "Webex"), ("com.webex", "Webex"),
        ("com.google.Chrome", "Chrome"), ("com.apple.WebKit.GPU", "Safari"), ("com.apple.Safari", "Safari"), ("company.thebrowser", "Arc"),
        ("com.brave.Browser", "Brave"), ("com.microsoft.edgemac", "Edge"), ("org.mozilla.firefox", "Firefox")]

    nonisolated static func name(forBundle id: String) -> String? { callApps.first { id.hasPrefix($0.prefix) }?.name }

    /// Called about once a second while the microphone is in use, and once with an empty set when it stops.
    var onTick: ((Set<String>) -> Void)?
    private var device = AudioObjectID(kAudioObjectUnknown)
    private var runningBlock: AudioObjectPropertyListenerBlock?
    private var defaultBlock: AudioObjectPropertyListenerBlock?
    private var timer: Timer?
    private(set) var watching = false

    func start() {
        guard !watching else { return }
        watching = true
        var addr = Self.address(kAudioHardwarePropertyDefaultInputDevice)
        let block: AudioObjectPropertyListenerBlock = { [weak self] _, _ in Task { @MainActor in self?.attachToDefaultDevice() } }
        defaultBlock = block
        AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &addr, .main, block)
        attachToDefaultDevice()
    }

    func stop() {
        guard watching else { return }
        watching = false
        detachDevice()
        if let b = defaultBlock {
            var addr = Self.address(kAudioHardwarePropertyDefaultInputDevice)
            AudioObjectRemovePropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &addr, .main, b)
        }
        defaultBlock = nil
        setTicking(false)
    }

    /// Keep checking even when the device listener is quiet (ArjunOS itself holds the mic while it records a meeting).
    var keepTicking = false { didSet { refresh() } }

    private func attachToDefaultDevice() {
        detachDevice()
        device = Self.prop(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultInputDevice, AudioObjectID(0)).first ?? AudioObjectID(kAudioObjectUnknown)
        guard device != kAudioObjectUnknown else { refresh(); return }
        var addr = Self.address(kAudioDevicePropertyDeviceIsRunningSomewhere)
        let block: AudioObjectPropertyListenerBlock = { [weak self] _, _ in Task { @MainActor in self?.refresh() } }
        runningBlock = block
        AudioObjectAddPropertyListenerBlock(device, &addr, .main, block)
        refresh()
    }

    private func detachDevice() {
        if let b = runningBlock, device != kAudioObjectUnknown {
            var addr = Self.address(kAudioDevicePropertyDeviceIsRunningSomewhere)
            AudioObjectRemovePropertyListenerBlock(device, &addr, .main, b)
        }
        runningBlock = nil; device = AudioObjectID(kAudioObjectUnknown)
    }

    private var micInUse: Bool {
        device != kAudioObjectUnknown && (Self.prop(device, kAudioDevicePropertyDeviceIsRunningSomewhere, UInt32(0)).first ?? 0) != 0
    }

    private func refresh() { setTicking(watching && (micInUse || keepTicking)) }

    private func setTicking(_ on: Bool) {
        if on, timer == nil {
            tick()
            let t = Timer(timeInterval: 1, repeats: true) { [weak self] _ in Task { @MainActor in self?.tick() } }
            RunLoop.main.add(t, forMode: .common); timer = t
        } else if !on, let t = timer {
            t.invalidate(); timer = nil; onTick?([])
        }
    }

    /// The Core Audio process scan runs off the main thread: it ticks every second for as long as the mic is in use.
    private func tick() {
        Task { [weak self] in
            let apps = await Task.detached(priority: .utility) { CallDetector.callAppsOnMic() }.value
            guard let self, self.timer != nil else { return }
            self.onTick?(apps)
        }
    }

    /// Names of call apps whose audio input is running now (macOS 14.2+ per-process audio objects).
    nonisolated static func callAppsOnMic() -> Set<String> {
        let own = Bundle.main.bundleIdentifier ?? "-"
        if #available(macOS 14.2, *) {
            return Set(prop(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyProcessObjectList, AudioObjectID(0)).compactMap { p -> String? in
                guard (prop(p, kAudioProcessPropertyIsRunningInput, UInt32(0)).first ?? 0) != 0, let bundle = string(p, kAudioProcessPropertyBundleID),
                      !bundle.hasPrefix(own) else { return nil }
                return name(forBundle: bundle)
            })
        }
        // macOS 14.0–14.1: no per-app answer. A native call app that is running while the mic is in use is the best guess.
        let native: Set<String> = ["Zoom", "Teams", "FaceTime", "Webex"]
        return Set(NSWorkspace.shared.runningApplications.compactMap { $0.bundleIdentifier.flatMap(name(forBundle:)) }.filter(native.contains))
    }

    // MARK: Core Audio helpers
    nonisolated static func address(_ sel: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(mSelector: sel, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    }

    nonisolated static func prop<T>(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector, _ zero: T) -> [T] {
        var a = address(sel), size: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(obj, &a, 0, nil, &size) == noErr, size > 0 else { return [] }
        var out = [T](repeating: zero, count: Int(size) / MemoryLayout<T>.stride)
        return AudioObjectGetPropertyData(obj, &a, 0, nil, &size, &out) == noErr ? out : []
    }

    nonisolated static func string(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector) -> String? {
        var a = address(sel)
        var value: Unmanaged<CFString>?, size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        guard AudioObjectGetPropertyData(obj, &a, 0, nil, &size, &value) == noErr else { return nil }
        return value?.takeRetainedValue() as String?
    }
}
