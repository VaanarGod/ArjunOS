// SPDX-License-Identifier: Apache-2.0
import Foundation
import Network

/// Watches the iPhone's network (Wi-Fi, cellular, VPN) so the app can reconnect when it changes, and tells whether the
/// Tailscale VPN looks active (a tunnel interface with a 100.64.0.0/10 or fd7a:115c:a1e0:: address). It only reads the phone's
/// own interfaces; it never sends anything anywhere.
@MainActor @Observable
final class NetworkWatch {
    var satisfied = true
    var wifi = false
    var cellular = false
    var vpnActive = false
    var tailscaleAddress: String?
    private(set) var changedInterface = false
    var onChange: (() -> Void)?

    private let monitor = NWPathMonitor()
    private var lastKinds: Set<String> = []

    init() {
        monitor.pathUpdateHandler = { [weak self] path in
            let ok = path.status == .satisfied
            let kinds = Set(path.availableInterfaces.map { "\($0.type)" })
            let wifi = path.usesInterfaceType(.wifi), cell = path.usesInterfaceType(.cellular)
            Task { @MainActor in self?.update(ok: ok, wifi: wifi, cell: cell, kinds: kinds) }
        }
        monitor.start(queue: DispatchQueue(label: "arjunos.network"))
    }

    private func update(ok: Bool, wifi: Bool, cell: Bool, kinds: Set<String>) {
        let first = lastKinds.isEmpty
        changedInterface = !first && kinds != lastKinds
        lastKinds = kinds
        satisfied = ok; self.wifi = wifi; cellular = cell
        refreshTunnel()
        if !first { onChange?() }
    }

    /// Reads the phone's interfaces for a Tailscale address (utun with 100.64/10 or Tailscale's IPv6 prefix).
    func refreshTunnel() {
        var found: String?; var anyTunnel = false
        var ifap: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifap) == 0, let first = ifap else { vpnActive = false; tailscaleAddress = nil; return }
        defer { freeifaddrs(ifap) }
        for p in sequence(first: first, next: { $0.pointee.ifa_next }) {
            let name = String(cString: p.pointee.ifa_name)
            guard name.hasPrefix("utun") || name.hasPrefix("ipsec"), let sa = p.pointee.ifa_addr else { continue }
            var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            let len = socklen_t(sa.pointee.sa_family == UInt8(AF_INET6) ? MemoryLayout<sockaddr_in6>.size : MemoryLayout<sockaddr_in>.size)
            guard sa.pointee.sa_family == UInt8(AF_INET) || sa.pointee.sa_family == UInt8(AF_INET6),
                  getnameinfo(sa, len, &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0 else { continue }
            let ip = String(cString: host)
            if ip.hasPrefix("fe80") { continue }
            anyTunnel = true
            if PhoneModel.isTailscaleHost(ip) { found = ip }
        }
        vpnActive = anyTunnel; tailscaleAddress = found
    }

    var summary: String {
        if !satisfied { return "No network" }
        let base = wifi ? "Wi-Fi" : (cellular ? "Cellular" : "Network")
        return tailscaleAddress != nil ? base + " + Tailscale" : base
    }
}
