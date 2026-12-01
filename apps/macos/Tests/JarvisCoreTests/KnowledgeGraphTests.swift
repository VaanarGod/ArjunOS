import XCTest
@testable import JarvisCore

/// The knowledge map's payloads (decoded from fixtures made by the REAL bridge) and the helpers that prepare a note for the reader.
final class KnowledgeGraphTests: XCTestCase {
    private func fixture(_ name: String) throws -> Data {
        let url = try XCTUnwrap(Bundle.module.url(forResource: name, withExtension: "json", subdirectory: "Fixtures"), "missing fixture \(name)")
        return try Data(contentsOf: url)
    }
    private func decode<T: Decodable>(_ type: T.Type, _ name: String) throws -> T {
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase
        return try d.decode(T.self, from: fixture(name))
    }

    // MARK: Contract (what the bridge really sends)

    func testGraphMetaDecodesFromTheRealBridge() throws {
        let m = try decode(KGGraphMeta.self, "knowledge_graph")
        XCTAssertEqual(m.exists, true); XCTAssertEqual(m.unchanged, false); XCTAssertEqual(m.truncated, false); XCTAssertEqual(m.indexing, false)
        XCTAssertEqual(m.stats?.notes, 10); XCTAssertEqual(m.stats?.links, 6); XCTAssertEqual(m.stats?.unresolved, 1); XCTAssertEqual(m.total, 10)
        XCTAssertEqual(m.categories?.first?.name, "Overview")
        XCTAssertEqual(m.categories?.map { $0.name }, ["Overview", "Topics", "People", "Groups", "Documents", "Notes", "Loose notes"])
        XCTAssertEqual(m.categories?.first { $0.name == "People" }?.color, "#5AA9FF")
        XCTAssertEqual(m.tags?.first?.tag, "ideas")
    }

    func testUnchangedAnswerIsTiny() throws {
        let m = try decode(KGGraphMeta.self, "knowledge_graph_unchanged")
        XCTAssertEqual(m.unchanged, true); XCTAssertNil(m.categories); XCTAssertNil(m.stats)
    }

    func testRawGraphIsValidJSONWithNodesAndEdgesForTheWebPage() throws {
        let obj = try XCTUnwrap(JSONSerialization.jsonObject(with: fixture("knowledge_graph")) as? [String: Any])
        let nodes = try XCTUnwrap(obj["nodes"] as? [[String: Any]]), edges = try XCTUnwrap(obj["edges"] as? [[Int]])
        XCTAssertEqual(nodes.count, 10); XCTAssertEqual(edges.count, 14)
        for key in ["id", "title", "category", "tags", "origin", "role", "degree"] { XCTAssertTrue(nodes[0][key] != nil, "the page needs \(key)") }
        for e in edges {
            XCTAssertEqual(e.count, 3)
            XCTAssertTrue(e[0] >= 0 && e[0] < nodes.count, "edge start \(e[0]) is not a node")
            XCTAssertTrue(e[1] >= 0 && e[1] < nodes.count, "edge end \(e[1]) is not a node")
        }
    }

    func testNoteDecodesWithLinksAndBacklinks() throws {
        let n = try decode(KGNote.self, "knowledge_note")
        XCTAssertEqual(n.path, "Topics/Conversations.md"); XCTAssertEqual(n.title, "Conversations"); XCTAssertEqual(n.category, "Topics"); XCTAssertEqual(n.origin, "arjunos")
        XCTAssertFalse(n.body.isEmpty); XCTAssertFalse(n.truncated)
        XCTAssertTrue(n.links.contains { $0.name == "Alex Rivera" && $0.path == "People/Alex Rivera.md" })
    }

    func testYourOwnNoteKeepsDanglingLinksAsNil() throws {
        let n = try decode(KGNote.self, "knowledge_note_yours")
        XCTAssertEqual(n.origin, "yours"); XCTAssertEqual(n.category, "Loose notes"); XCTAssertEqual(n.tags, ["ideas"])
        XCTAssertEqual(n.links.map { $0.name }, ["Alex Rivera", "Nobody Here"])
        XCTAssertEqual(n.links[0].path, "People/Alex Rivera.md"); XCTAssertNil(n.links[1].path)
    }

    func testSearchHitsDecode() throws {
        struct R: Decodable { let results: [KGSearchHit] }
        let r = try decode(R.self, "knowledge_graph_search")
        XCTAssertEqual(r.results.map { $0.path }, ["People/Alex Rivera.md", "Topics/Conversations.md"])
        XCTAssertTrue(r.results.contains { $0.excerpt.lowercased().contains("birthday") })
    }

    // MARK: Encoding

    func testEncodeEscapesEverythingThatCouldBreakAQuery() {
        let e = KGMarkdown.encode("People/Tom & Jerry+1=2 #x?.md")
        for bad in ["&", "+", "=", "/", " ", "#", "?"] { XCTAssertFalse(e.contains(bad), "\(bad) must be escaped in \(e)") }
        XCTAssertEqual(e.removingPercentEncoding, "People/Tom & Jerry+1=2 #x?.md")
        XCTAssertEqual(KGMarkdown.encode("Plain-name_1.md"), "Plain-name_1.md")
    }

    func testNoteLinksRoundTrip() throws {
        for path in ["People/Alex Rivera.md", "Notes/Tom & Jerry+1=2.md", "Ünï/日本語 note.md", "A/b (c) [d].md", "100% real.md"] {
            let link = KGMarkdown.noteLink(path)
            let url = try XCTUnwrap(URL(string: link), "not a URL: \(link)")
            XCTAssertEqual(url.scheme, "kbnote"); XCTAssertEqual(KGMarkdown.path(from: url), path)
            XCTAssertFalse(link.contains(" ") || link.contains("(") || link.contains(")"), "would break a markdown link: \(link)")
        }
        XCTAssertNil(KGMarkdown.path(from: URL(string: "https://example.com/?path=x")!))
        XCTAssertNil(KGMarkdown.path(from: URL(string: "kbnote://open?other=x")!))
    }

    // MARK: Link names (must agree with the bridge's link_key)

    func testLinkKeyMatchesTheBridge() {
        XCTAssertEqual(KGMarkdown.linkKey("Alex Rivera"), "alex rivera")
        XCTAssertEqual(KGMarkdown.linkKey("  People/Alex Rivera.MD "), "people/alex rivera")
        XCTAssertEqual(KGMarkdown.linkKey("Taxes#Heading"), "taxes")
        XCTAssertEqual(KGMarkdown.linkKey("Taxes^block"), "taxes")
        XCTAssertEqual(KGMarkdown.linkKey("Alex|Al"), "alex")
        XCTAssertEqual(KGMarkdown.linkKey("A\\B"), "a/b")
        XCTAssertEqual(KGMarkdown.linkKey("/A/B/"), "a/b")
    }

    // MARK: Wikilinks in the reader

    private let links = [KGLink(name: "Alex Rivera", path: "People/Alex Rivera.md"), KGLink(name: "Taxes", path: "Documents/Taxes.md"),
                         KGLink(name: "Ghost", path: nil), KGLink(name: "A/B c", path: "A/B c.md")]

    func testWikilinksBecomeNoteLinks() {
        let out = KGMarkdown.linkWikilinks("See [[Alex Rivera]] and [[alex rivera|Al]] and [[Taxes#Totals]].", links: links)
        XCTAssertEqual(out, "See [Alex Rivera](\(KGMarkdown.noteLink("People/Alex Rivera.md"))) and [Al](\(KGMarkdown.noteLink("People/Alex Rivera.md"))) and [Taxes](\(KGMarkdown.noteLink("Documents/Taxes.md"))).")
    }

    func testUnresolvedAndEmbedsBecomePlainText() {
        XCTAssertEqual(KGMarkdown.linkWikilinks("[[Ghost]] and [[Nobody|someone]] and ![[Taxes]]", links: links), "Ghost and someone and Taxes")
    }

    func testPathStyleLinksAndCodeBlocksAndNoLinks() {
        XCTAssertTrue(KGMarkdown.linkWikilinks("[[A/B c]]", links: links).hasPrefix("[A/B c](kbnote://open?path=A%2FB%20c.md)"))
        let code = "```\n[[Taxes]]\n```\n[[Taxes]]"
        let out = KGMarkdown.linkWikilinks(code, links: links)
        XCTAssertTrue(out.hasPrefix("```\n[[Taxes]]\n```\n[Taxes]("))
        XCTAssertEqual(KGMarkdown.linkWikilinks("no links, [single] brackets", links: links), "no links, [single] brackets")
        XCTAssertEqual(KGMarkdown.linkWikilinks("[[Taxes]] [[Taxes]]", links: []), "Taxes Taxes")
    }

    // MARK: Blocks

    func testBlocksOfARealisticNote() {
        let md = """
        # Alex Rivera

        Direct messages with Alex.
        Second line of the same paragraph.

        ## Notes, newest first
        - Mar 07: **Moving plans**
          - nested item
        * star bullet
        1. first
        2. second
        > quoted words
        ---
        ```
        code [[x]]
        more
        ```
        Tail
        """
        XCTAssertEqual(KGMarkdown.blocks(md), [
            .heading(1, "Alex Rivera"), .paragraph("Direct messages with Alex. Second line of the same paragraph."),
            .heading(2, "Notes, newest first"), .bullet(0, "Mar 07: **Moving plans**"), .bullet(1, "nested item"), .bullet(0, "star bullet"),
            .numbered("1", "first"), .numbered("2", "second"), .quote("quoted words"), .rule, .code("code [[x]]\nmore"), .paragraph("Tail"),
        ])
    }

    func testBlocksEdgeCases() {
        XCTAssertEqual(KGMarkdown.blocks(""), [])
        XCTAssertEqual(KGMarkdown.blocks("#hashtag not heading"), [.paragraph("#hashtag not heading")])
        XCTAssertEqual(KGMarkdown.blocks("####### seven"), [.paragraph("####### seven")])
        XCTAssertEqual(KGMarkdown.blocks("```\nunclosed"), [.code("unclosed")])
        XCTAssertEqual(KGMarkdown.blocks("3.14 is pi"), [.paragraph("3.14 is pi")])
        XCTAssertEqual(KGMarkdown.blocks("a\r\nb\r\n"), [.paragraph("a b")])
        XCTAssertEqual(KGMarkdown.blocks("- a\n\n- b"), [.bullet(0, "a"), .bullet(0, "b")])
        XCTAssertEqual(KGMarkdown.blocks("--"), [.paragraph("--")])
    }

    func testTheWholePipelineOnARealGeneratedNote() throws {
        let n = try decode(KGNote.self, "knowledge_note")
        let blocks = KGMarkdown.blocks(KGMarkdown.linkWikilinks(n.body, links: n.links))
        XCTAssertFalse(blocks.isEmpty)
        let text = blocks.map { b -> String in switch b { case .bullet(_, let t), .paragraph(let t), .quote(let t), .heading(_, let t): return t; default: return "" } }.joined(separator: "\n")
        XCTAssertFalse(text.contains("[["), "no raw wikilink should reach the reader")
        XCTAssertTrue(text.contains("kbnote://open?path="), "resolved links become in-app links")
    }
}
