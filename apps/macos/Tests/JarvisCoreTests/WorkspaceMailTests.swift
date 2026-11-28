// SPDX-License-Identifier: AGPL-3.0-only
import XCTest
@testable import JarvisCore

/// Workspace → Mail: the JSON the bridge sends and the bodies the app sends.
final class WorkspaceMailTests: XCTestCase {
    private func decoder() -> JSONDecoder { let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d }
    private func encoded<T: Encodable>(_ v: T) throws -> [String: Any] {
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase
        return try XCTUnwrap(JSONSerialization.jsonObject(with: e.encode(v)) as? [String: Any])
    }

    func testInboxDecodesWithTriage() throws {
        let json = #"{"messages": [{"uid": "2", "from": "Asha <asha@example.org>", "to": "me@example.com", "subject": "Lunch?", "date": "2026-11-24T10:00:00+00:00", "message_id": "<b@x>", "unread": true, "flagged": false, "snippet": "Free on Friday?", "triage": {"score": 2, "tags": ["reply-soon"], "spam": false, "reason": "asks about lunch", "subject": "Lunch?", "from": "Asha", "triage_version": 1, "message_id": "<b@x>", "unread": true, "ts": 1.0, "by": "model"}}, {"uid": "1", "from": "Shop", "to": null, "subject": "Sale", "date": "", "message_id": "", "unread": false, "flagged": false, "snippet": "", "triage": null}]}"#
        let l = try decoder().decode(MailList.self, from: Data(json.utf8))
        XCTAssertEqual(l.messages.map(\.id), ["2", "1"])
        XCTAssertEqual(l.messages[0].triage?.label, "Reply soon"); XCTAssertEqual(l.messages[0].messageId, "<b@x>")
        XCTAssertNil(l.messages[1].triage)
        let acc = try decoder().decode(MailAccount.self, from: Data(#"{"imap_host": null, "imap_port": null, "smtp_host": null, "smtp_port": null, "smtp_security": null, "username": null, "from_address": null, "display_name": null, "configured": false, "offline": false}"#.utf8))
        XCTAssertFalse(acc.configured)
    }

    func testReplyDraftAndSendBodies() throws {
        let d = try decoder().decode(MailReplyDraft.self, from: Data(#"{"body": "Hi", "to": "a@x", "subject": "Re: Lunch?", "in_reply_to": "<b@x>", "references": ""}"#.utf8))
        XCTAssertEqual(d.inReplyTo, "<b@x>")
        let send = try encoded(BridgeClient.MailSend(to: "a@x", cc: "", subject: "Re: Lunch?", body: "Hi", inReplyTo: "<b@x>", references: "", confirm: true))
        XCTAssertEqual(send["confirm"] as? Bool, true); XCTAssertEqual(send["in_reply_to"] as? String, "<b@x>")
        let acc = try encoded(BridgeClient.MailAccountBody(imapHost: "imap.gmail.com", smtpHost: "smtp.gmail.com", username: "me@gmail.com", password: nil))
        XCTAssertEqual(acc["smtp_security"] as? String, "ssl"); XCTAssertEqual(acc["imap_port"] as? Int, 993); XCTAssertNil(acc["password"] as? String)
    }
}
