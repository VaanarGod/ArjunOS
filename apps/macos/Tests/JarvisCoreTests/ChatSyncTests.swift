import XCTest
@testable import JarvisCore

/// Phone ↔ Mac chat sync: what one sync downloads, uploads and deletes; and the files read the same on both sides.
final class ChatSyncTests: XCTestCase {
    let a = UUID(), b = UUID(), c = UUID(), d = UUID(), e = UUID()
    func t(_ s: Double) -> Date { Date(timeIntervalSince1970: 1_000_000 + s) }

    func testNewestWinsAndDeletionsFollow() {
        let p = ChatSyncPlan.plan(
            local: [a: t(10), b: t(50.7), c: t(5), d: t(30)],
            remote: [a: t(20), b: t(50), e: t(1)],
            known: [c: t(5), d: t(20)],
            deletedHere: [e])
        XCTAssertEqual(p.download, [a])                       // the Mac's copy is newer
        XCTAssertEqual(Set(p.upload), [d])                    // d changed on the phone after the Mac deleted it: kept and sent back
        XCTAssertEqual(p.deleteLocal, [c])                    // deleted on the Mac, unchanged on the phone
        XCTAssertEqual(p.deleteRemote, [e])                   // deleted on the phone while offline
        XCTAssertFalse(p.upload.contains(b))                  // same second: no change
        let fresh = ChatSyncPlan.plan(local: [a: t(1)], remote: [:], known: [:], deletedHere: [])
        XCTAssertEqual(fresh.upload, [a])                     // a new phone chat goes to the Mac
    }

    func testConversationRoundTripsInTheMacFileFormat() throws {
        var conv = Conversation(title: "Hi", messages: [ChatMessage(role: "user", content: "x")])
        conv.messages[0].attachments = [Attachment(name: "Photo.jpg", kind: "image", bytes: 3, text: "EXIT", imageBase64: "/9j/")]
        let data = try ChatSyncPlan.encoder.encode(conv)
        let back = try ChatSyncPlan.decoder.decode(Conversation.self, from: data)
        XCTAssertEqual(back.id, conv.id)
        XCTAssertEqual(back.messages.first?.attachments?.first?.text, "EXIT")
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        let stamp = try XCTUnwrap(json["updatedAt"] as? String)
        XCTAssertEqual(ChatSyncPlan.date(stamp).map(ChatSyncPlan.seconds), ChatSyncPlan.seconds(conv.updatedAt))
    }
}

/// Wi-Fi first at home, Tailscale first away; only private addresses.
final class CompanionRoutesTests: XCTestCase {
    func testOrder() {
        let known = ["192.168.1.20", "tanish-mac.local", "100.101.1.2", "8.8.8.8", "127.0.0.1"]
        XCTAssertEqual(CompanionRoutes.order(paired: "100.101.1.2", known: known, onWiFi: true), ["192.168.1.20", "tanish-mac.local", "100.101.1.2"])
        XCTAssertEqual(CompanionRoutes.order(paired: "192.168.1.20", known: known, onWiFi: false), ["100.101.1.2", "192.168.1.20", "tanish-mac.local"])
        XCTAssertEqual(CompanionRoutes.order(paired: "10.0.0.4", known: [], onWiFi: true), ["10.0.0.4"])
    }
}
