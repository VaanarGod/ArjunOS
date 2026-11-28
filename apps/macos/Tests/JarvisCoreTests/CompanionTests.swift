import XCTest
@testable import JarvisCore

/// The iPhone app's pairing: only codes for the Mac on a private network are accepted.
final class CompanionTests: XCTestCase {
    func testParsesTheMacsPairingLinkAndJSON() {
        let tok = String(repeating: "a", count: 32)
        let p = CompanionPairingInfo.parse("http://192.168.1.20:8755/#t=\(tok)")
        XCTAssertEqual(p, CompanionPairingInfo(host: "192.168.1.20", port: 8755, token: tok))
        XCTAssertEqual(CompanionPairingInfo.parse("{\"v\":1,\"host\":\"100.101.1.2\",\"port\":8755,\"token\":\"\(tok)\"}")?.host, "100.101.1.2")
        XCTAssertEqual(p?.baseURL?.absoluteString, "http://192.168.1.20:8755")
    }

    func testRefusesPublicHostsAndShortTokens() {
        let tok = String(repeating: "a", count: 32)
        XCTAssertNil(CompanionPairingInfo.parse("http://example.com:8755/#t=\(tok)"))
        XCTAssertNil(CompanionPairingInfo.parse("http://8.8.8.8:8755/#t=\(tok)"))
        XCTAssertNil(CompanionPairingInfo.parse("http://192.168.1.20:8755/#t=short"))
        XCTAssertNil(CompanionPairingInfo.parse("hello"))
        XCTAssertTrue(CompanionPairingInfo.isPrivateHost("mac.tail1234.ts.net"))
        XCTAssertFalse(CompanionPairingInfo.isPrivateHost("172.32.0.1"))
    }
}
