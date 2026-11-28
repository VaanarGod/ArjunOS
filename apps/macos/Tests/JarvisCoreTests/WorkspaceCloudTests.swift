// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Settings → Cloud models: the JSON the bridge sends (copied from the live Python endpoint) and the bodies the app sends.
final class WorkspaceCloudTests: XCTestCase {
    private func decoder() -> JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }

    func testStatusDecodes() throws {
        let json = #"""
        {"offline_mode": false, "share_personal_context": false, "providers": [{"id": "openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1", "kind": "openai", "key_url": "https://platform.openai.com/api-keys", "key_prefix": "sk-", "connected": true, "enabled": true}, {"id": "anthropic", "label": "Anthropic", "base_url": "https://api.anthropic.com/v1", "kind": "anthropic", "key_url": "https://console.anthropic.com/settings/keys", "key_prefix": "sk-ant-", "connected": false, "enabled": false}]}
        """#
        let s = try decoder().decode(CloudStatus.self, from: Data(json.utf8))
        XCTAssertFalse(s.offlineMode); XCTAssertFalse(s.sharePersonalContext)
        XCTAssertEqual(s.providers.map(\.id), ["openai", "anthropic"])
        XCTAssertTrue(s.providers[0].connected); XCTAssertEqual(s.providers[1].kind, "anthropic"); XCTAssertEqual(s.providers[1].keyPrefix, "sk-ant-")
    }

    func testConnectResultDecodesBothOutcomes() throws {
        let ok = try decoder().decode(CloudConnectResult.self, from: Data(#"{"id":"openai","endpoint":"cloud:openai","label":"OpenAI","test":{"ok":true,"models":2}}"#.utf8))
        XCTAssertTrue(ok.test.ok); XCTAssertEqual(ok.test.models, 2)
        let bad = try decoder().decode(CloudConnectResult.self, from: Data(#"{"id":"openai","endpoint":"cloud:openai","label":"OpenAI","test":{"ok":false,"error":{"kind":"auth","message":"HTTP 401: bad key","status":401}}}"#.utf8))
        XCTAssertFalse(bad.test.ok); XCTAssertEqual(bad.test.error?.kind, "auth")
    }

    func testConnectBodyUsesSnakeCase() throws {
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: e.encode(BridgeClient.CloudConnectBody(apiKey: "sk-1", baseUrl: "https://x/v1", label: "X"))) as? [String: Any])
        XCTAssertEqual(obj["api_key"] as? String, "sk-1"); XCTAssertEqual(obj["base_url"] as? String, "https://x/v1")
    }

    func testCloudEndpointKeys() {
        XCTAssertTrue(CloudEndpoint.isCloud("cloud:openai")); XCTAssertEqual(CloudEndpoint.providerID("cloud:openai"), "openai")
        XCTAssertNil(CloudEndpoint.providerID("127.0.0.1:11434"))
    }
}
