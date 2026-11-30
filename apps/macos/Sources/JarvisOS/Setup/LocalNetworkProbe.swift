import Foundation
import Network

/// macOS has no API that reports the Local Network permission, so this browses for ArjunOS's own Bonjour type for a moment:
/// a "policy denied" error means it is off; a browse that runs without that error means it is on. The first browse is what makes
/// macOS ask, so it only runs after the person pressed Allow once (`asked`). Needs NSBonjourServices = _arjunos._tcp in Info.plist.
@MainActor
enum LocalNetworkProbe {
    static let askedKey = "setupLocalNetworkAsked"
    static var asked: Bool { UserDefaults.standard.bool(forKey: askedKey) }

    /// true = allowed, false = blocked (or the macOS question is still open), nil = could not tell.
    static func check(wait seconds: Double = 2.5) async -> Bool? {
        guard Bundle.main.bundleIdentifier != nil else { return nil }       // `swift run` builds have no Info.plist to declare it
        UserDefaults.standard.set(true, forKey: askedKey)
        let browser = NWBrowser(for: .bonjour(type: "_arjunos._tcp", domain: "local."), using: .tcp)
        let box = Box()
        browser.stateUpdateHandler = { state in
            switch state {
            case .ready: box.set(true, final: false)
            case .waiting(let e), .failed(let e):
                if case .dns(let code) = e, code == -65570 { box.set(false, final: true) }       // kDNSServiceErr_PolicyDenied
                else { box.set(nil, final: false) }
            default: break
            }
        }
        browser.start(queue: .main)
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline && !box.isFinal { try? await Task.sleep(nanoseconds: 200_000_000) }
        browser.cancel()
        return box.value
    }

    private final class Box: @unchecked Sendable {
        private let lock = NSLock()
        private var _value: Bool?, _final = false
        func set(_ v: Bool?, final: Bool) { lock.lock(); if !_final { _value = v; _final = final }; lock.unlock() }
        var value: Bool? { lock.lock(); defer { lock.unlock() }; return _value }
        var isFinal: Bool { lock.lock(); defer { lock.unlock() }; return _final }
    }
}
