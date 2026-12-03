// SPDX-License-Identifier: Apache-2.0
// The Mac app's side of the look it shares with paired phones (/v1/companion/appearance on the loopback bridge).
import Foundation

extension BridgeClient {
    struct SharedAppearanceBox: Codable { var appearance: SharedAppearance? }
    public func sharedAppearance() async throws -> SharedAppearance? {
        try await send("GET", "/v1/companion/appearance", as: SharedAppearanceBox.self).appearance
    }
    @discardableResult
    public func setSharedAppearance(_ a: SharedAppearance) async throws -> SharedAppearance? {
        try await send("PUT", "/v1/companion/appearance", body: a, as: SharedAppearanceBox.self).appearance
    }
}
