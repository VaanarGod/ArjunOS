import XCTest
@testable import JarvisCore

final class KnowledgeAskTests: XCTestCase {
    func testDecodesBridgeAnswer() throws {
        let json = #"""
        {"question":"When is the hike?","answer":"In April [1].","cited":[1],"problem":null,
         "sources":[{"n":1,"origin":"knowledge","path":"Groups/Hiking Club.md","title":"Hiking Club","heading":null,"excerpt":"The club plans a hike",
                     "score":2.5,"kind":"group","app":"WhatsApp","file":null}]}
        """#
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        let a = try d.decode(KAAnswer.self, from: Data(json.utf8))
        XCTAssertEqual(a.sources.first?.app, "WhatsApp"); XCTAssertNil(a.sources.first?.file); XCTAssertEqual(a.cited, [1])
    }

    func testCitationsBecomeLinksOnlyForRealSources() throws {
        let md = KACitations.linked("Alex helps [1][2]. Not [9]. Link [x](https://a.b) stays.", count: 2)
        XCTAssertTrue(md.contains("[\\[1\\]](arjunask://source/1)[\\[2\\]](arjunask://source/2)"))
        XCTAssertTrue(md.contains("Not [9]."))
        let s = try AttributedString(markdown: md, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))
        let links = s.runs.compactMap { $0.link }
        XCTAssertEqual(links.compactMap(KACitations.number(from:)), [1, 2])
        XCTAssertTrue(String(s.characters).contains("Alex helps [1][2]."))
        XCTAssertNil(KACitations.number(from: URL(string: "https://source/1")!))
    }
}
