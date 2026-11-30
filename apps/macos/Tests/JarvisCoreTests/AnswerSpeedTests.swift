import XCTest
@testable import JarvisCore

final class AnswerSpeedTests: XCTestCase {
    func testSpeedFromTokensOrEstimatedFromCharacters() {
        let t0 = Date(timeIntervalSince1970: 1000)
        let (tps, est) = try! XCTUnwrap(ChatMessage.speed(tokens: 101, characters: 400, first: t0, last: t0.addingTimeInterval(2)))
        XCTAssertEqual(tps, 50, accuracy: 0.001); XCTAssertFalse(est)
        let (e, est2) = try! XCTUnwrap(ChatMessage.speed(tokens: nil, characters: 400, first: t0, last: t0.addingTimeInterval(4)))
        XCTAssertEqual(e, 25, accuracy: 0.001); XCTAssertTrue(est2)
        XCTAssertNil(ChatMessage.speed(tokens: 3, characters: 10, first: t0, last: t0.addingTimeInterval(0.05)), "too short to time")
        XCTAssertNil(ChatMessage.speed(tokens: nil, characters: 400, first: nil, last: t0))
        var m = ChatMessage(role: "assistant", content: "x")
        XCTAssertNil(m.speedLabel)
        m.tokensPerSecond = 42.345; XCTAssertEqual(m.speedLabel, "42.3 tok/s")
        m.speedEstimated = true; m.tokensPerSecond = 123.4; XCTAssertEqual(m.speedLabel, "≈ 123 tok/s")
        let data = try! JSONEncoder().encode(m)
        XCTAssertEqual(try! JSONDecoder().decode(ChatMessage.self, from: data).speedLabel, "≈ 123 tok/s")
        XCTAssertNoThrow(try JSONDecoder().decode(ChatMessage.self, from: Data(#"{"id":"\#(UUID().uuidString)","role":"user","content":"hi","createdAt":0}"#.utf8)), "older saved chats still load")
    }
}
