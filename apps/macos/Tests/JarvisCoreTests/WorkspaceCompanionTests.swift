// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Settings → Remote access: the JSON the bridge sends.
final class WorkspaceCompanionTests: XCTestCase {
    private func decoder() -> JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testStatusAndPairingDecode() throws {
        let st = #"{"enabled": true, "running": true, "port": 8766, "error": null, "addresses": [{"host": "192.168.1.2", "tailscale": false, "url": "http://192.168.1.2:8766/"}, {"host": "100.90.1.1", "tailscale": true, "url": "http://100.90.1.1:8766/"}], "devices": [{"id": "ab12cd34", "name": "iPhone", "prefix": "arj_abcd", "created": 1795800000.5, "last_used": null}]}"#
        let s = try decoder().decode(CompanionStatus.self, from: Data(st.utf8))
        XCTAssertTrue(s.running); XCTAssertEqual(s.addresses.map(\.tailscale), [false, true]); XCTAssertNil(s.devices.first?.lastUsed)
        let p = #"{"device": {"id": "ab12cd34", "name": "iPhone", "prefix": "arj_abcd", "created": 1.0, "last_used": null}, "token": "arj_x", "host": "100.90.1.1", "port": 8766, "url": "http://100.90.1.1:8766/#t=arj_x", "payload": {"v": 1, "host": "100.90.1.1", "port": 8766, "token": "arj_x"}}"#
        let pr = try decoder().decode(CompanionPairing.self, from: Data(p.utf8))
        XCTAssertTrue(pr.url.hasSuffix("#t=arj_x"))
    }
}
