import Foundation

// SPDX-License-Identifier: AGPL-3.0-only
// The 3D knowledge map: payloads of the bridge routes /v1/knowledge/graph, /graph/search and /note, three client calls, and the pure helpers that turn a
// note's markdown into something the reader can show (wikilinks become tappable links, then blocks). No UI here, so all of it is unit-tested.

public struct KGCategory: Decodable, Identifiable, Hashable, Sendable {
    public let name: String
    public let count: Int
    public let color: String
    public var id: String { name }
}

public struct KGTag: Decodable, Identifiable, Hashable, Sendable {
    public let tag: String
    public let count: Int
    public var id: String { tag }
}

public struct KGStats: Decodable, Hashable, Sendable {
    public let notes: Int
    public let links: Int
    public let orphans: Int
    public let unresolved: Int
}

/// A graph response without its nodes and edges. Those travel to the web view as the raw JSON the bridge sent (see `KGGraphPayload.json`),
/// so thousands of notes are never decoded and re-encoded on the way. An "unchanged" answer carries only `version` and `unchanged`.
public struct KGGraphMeta: Decodable, Sendable {
    public let version: String
    public let unchanged: Bool?
    public let root: String?
    public let exists: Bool?
    public let total: Int?
    public let truncated: Bool?
    public let indexing: Bool?
    public let categories: [KGCategory]?
    public let tags: [KGTag]?
    public let stats: KGStats?
}

public struct KGGraphPayload: Sendable {
    public let meta: KGGraphMeta
    public let json: String
}

public struct KGLink: Decodable, Hashable, Sendable {
    public let name: String
    public let path: String?            // nil: the note this link names does not exist (yet)
}

public struct KGBacklink: Decodable, Identifiable, Hashable, Sendable {
    public let path: String
    public let title: String
    public var id: String { path }
}

public struct KGNote: Decodable, Sendable {
    public let path: String
    public let title: String
    public let category: String
    public let folder: String
    public let tags: [String]
    public let body: String
    public let truncated: Bool
    public let links: [KGLink]
    public let backlinks: [KGBacklink]
    public let mtime: Double
    public let size: Int
    public let origin: String           // "arjunos" (written by the knowledge pipeline) or "yours"
}

public struct KGSearchHit: Decodable, Identifiable, Hashable, Sendable {
    public let path: String
    public let title: String
    public let excerpt: String
    public let score: Double
    public var id: String { path }
}

private struct KGSearchResponse: Decodable { let results: [KGSearchHit] }

// MARK: - Client

extension BridgeClient {
    /// The body of a GET as it came, for callers that pass JSON on without looking inside it.
    public func getRaw(_ path: String, timeout: TimeInterval = BridgeClient.defaultTimeout) async throws -> Data {
        let req = makeRequest(path, timeout: timeout)
        let data: Data, resp: URLResponse
        do { (data, resp) = try await session.data(for: req) }
        catch { throw BridgeClient.bridgeError(error) }
        guard let http = resp as? HTTPURLResponse else { throw BridgeError.transport("non-HTTP response") }
        guard (200..<300).contains(http.statusCode) else {
            let msg = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])
                .flatMap { ($0["detail"] ?? $0["error"]) as? String } ?? "request failed"
            throw BridgeError.http(status: http.statusCode, message: msg)
        }
        return data
    }

    /// The map of the knowledge base. Pass the `version` you already have: if nothing changed the answer is tiny and `meta.unchanged` is true.
    public func knowledgeGraph(known: String? = nil) async throws -> KGGraphPayload {
        var path = "/v1/knowledge/graph"
        if let known, !known.isEmpty { path += "?known=" + KGMarkdown.encode(known) }
        let data = try await getRaw(path, timeout: 60)
        guard let json = String(data: data, encoding: .utf8) else { throw BridgeError.decoding("the map was not valid text") }
        do { return KGGraphPayload(meta: try decoder.decode(KGGraphMeta.self, from: data), json: json) }
        catch { throw BridgeError.decoding(String(describing: error)) }
    }

    public func knowledgeNote(path: String) async throws -> KGNote {
        try await get("/v1/knowledge/note?path=" + KGMarkdown.encode(path))
    }

    public func knowledgeGraphSearch(_ query: String, limit: Int = 60) async throws -> [KGSearchHit] {
        let r: KGSearchResponse = try await get("/v1/knowledge/graph/search?q=" + KGMarkdown.encode(query) + "&limit=\(limit)")
        return r.results
    }
}

// MARK: - Markdown for the reader

public enum KGBlock: Equatable, Sendable {
    case heading(Int, String)
    case paragraph(String)
    case bullet(Int, String)            // nesting depth, text
    case numbered(String, String)       // the number as written, text
    case quote(String)
    case code(String)
    case rule
}

public enum KGMarkdown {
    public static let noteScheme = "kbnote"

    private static let strict: CharacterSet = {
        var s = CharacterSet.alphanumerics
        s.insert(charactersIn: "-._~")
        return s
    }()

    /// Percent-encoding for a value that goes into a URL query. Stricter than `.urlQueryAllowed`, which leaves `&`, `+` and `=` alone:
    /// a note called "Tom & Jerry.md" would otherwise corrupt the request.
    public static func encode(_ s: String) -> String { s.addingPercentEncoding(withAllowedCharacters: strict) ?? "" }

    /// The in-app link for a note: tapping it in the reader opens that note on the map instead of leaving the app.
    public static func noteLink(_ path: String) -> String { "\(noteScheme)://open?path=\(encode(path))" }

    public static func path(from url: URL) -> String? {
        guard url.scheme == noteScheme,
              let q = URLComponents(url: url, resolvingAgainstBaseURL: false)?.percentEncodedQuery,
              q.hasPrefix("path=") else { return nil }
        return String(q.dropFirst(5)).removingPercentEncoding
    }

    /// Compares link names the way the bridge does: no `.md`, no alias / heading / block part, lower case, `/` as separator.
    public static func linkKey(_ name: String) -> String {
        var n = name.trimmingCharacters(in: .whitespaces)
        if let cut = n.firstIndex(where: { $0 == "|" || $0 == "#" || $0 == "^" }) { n = String(n[..<cut]) }
        n = n.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: "\\", with: "/")
        if n.lowercased().hasSuffix(".md") { n = String(n.dropLast(3)) }
        return n.trimmingCharacters(in: CharacterSet(charactersIn: "/")).lowercased()
    }

    /// `[[Name]]`, `[[Name|label]]` and `[[Name#Heading]]` become links to that note when the bridge resolved it; unresolved ones (and embeds) become plain text.
    /// Code blocks are left alone.
    public static func linkWikilinks(_ body: String, links: [KGLink]) -> String {
        var byKey: [String: String] = [:]
        for l in links { if let p = l.path { byKey[linkKey(l.name)] = p } }
        guard body.contains("[["), let re = try? NSRegularExpression(pattern: #"!?\[\[([^\[\]\n]+)\]\]"#) else { return body }
        var out: [String] = []
        var fenced = false
        for line in body.components(separatedBy: "\n") {
            if line.trimmingCharacters(in: .whitespaces).hasPrefix("```") { fenced.toggle(); out.append(line); continue }
            if fenced || !line.contains("[[") { out.append(line); continue }
            let ns = line as NSString
            var result = ""
            var last = 0
            for m in re.matches(in: line, range: NSRange(location: 0, length: ns.length)) {
                result += ns.substring(with: NSRange(location: last, length: m.range.location - last))
                let inner = ns.substring(with: m.range(at: 1))
                let parts = inner.split(separator: "|", maxSplits: 1, omittingEmptySubsequences: false).map(String.init)
                var written = parts[0]
                if let h = written.firstIndex(where: { $0 == "#" || $0 == "^" }) { written = String(written[..<h]) }
                let label = (parts.count > 1 ? parts[1] : written).trimmingCharacters(in: .whitespaces)
                let isEmbed = ns.substring(with: m.range).hasPrefix("!")
                if !isEmbed, let p = byKey[linkKey(written)] { result += "[\(label)](\(noteLink(p)))" } else { result += label }
                last = m.range.location + m.range.length
            }
            result += ns.substring(from: last)
            out.append(result)
        }
        return out.joined(separator: "\n")
    }

    /// A note's markdown as simple blocks (inline formatting is left in the text for the view to interpret).
    public static func blocks(_ markdown: String) -> [KGBlock] {
        var out: [KGBlock] = []
        var para: [String] = []
        var code: [String]? = nil
        func flush() { if !para.isEmpty { out.append(.paragraph(para.joined(separator: " "))); para = [] } }

        for raw in markdown.components(separatedBy: "\n") {
            let line = raw.replacingOccurrences(of: "\r", with: "")
            let t = line.trimmingCharacters(in: .whitespaces)
            if t.hasPrefix("```") {
                if let c = code { out.append(.code(c.joined(separator: "\n"))); code = nil } else { flush(); code = [] }
                continue
            }
            if code != nil { code?.append(line); continue }
            if t.isEmpty { flush(); continue }
            if t.count >= 3, t.allSatisfy({ $0 == "-" || $0 == "*" || $0 == "_" }) { flush(); out.append(.rule); continue }
            if t.hasPrefix("#") {
                let hashes = t.prefix(while: { $0 == "#" })
                if hashes.count <= 6, t.dropFirst(hashes.count).first == " " {
                    flush(); out.append(.heading(hashes.count, String(t.dropFirst(hashes.count)).trimmingCharacters(in: .whitespaces))); continue
                }
            }
            if t.hasPrefix("- ") || t.hasPrefix("* ") || t.hasPrefix("+ ") {
                let indent = line.prefix(while: { $0 == " " || $0 == "\t" }).count
                flush(); out.append(.bullet(min(indent / 2, 4), String(t.dropFirst(2)).trimmingCharacters(in: .whitespaces))); continue
            }
            if let dot = t.firstIndex(of: "."), dot != t.startIndex, t[t.startIndex..<dot].allSatisfy({ $0.isNumber }),
               t[t.index(after: dot)...].hasPrefix(" ") {
                flush(); out.append(.numbered(String(t[..<dot]), String(t[t.index(after: dot)...]).trimmingCharacters(in: .whitespaces))); continue
            }
            if t.hasPrefix(">") { flush(); out.append(.quote(String(t.dropFirst(1)).trimmingCharacters(in: .whitespaces))); continue }
            para.append(t)
        }
        if let c = code { out.append(.code(c.joined(separator: "\n"))) }
        flush()
        return out
    }
}
