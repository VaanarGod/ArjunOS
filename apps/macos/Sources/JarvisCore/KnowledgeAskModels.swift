import Foundation

// SPDX-License-Identifier: AGPL-3.0-only
// Ask your Knowledge: the payload of POST /v1/knowledge/ask, the client call, and the pure helper that turns the answer's [1], [2]…
// citations into tappable links. No UI here, so it is unit-tested.

public struct KASource: Decodable, Identifiable, Hashable, Sendable {
    public let n: Int
    public let origin: String           // "knowledge" (the personal knowledge base) or "obsidian" (the person's vault)
    public let path: String             // relative to that folder
    public let title: String
    public let heading: String?
    public let excerpt: String
    public let score: Double
    public let kind: String             // topic, person, group, document, apple_note, photos, note
    public let app: String?             // where the original lives: iMessage, WhatsApp, Files, Apple Notes, Photos, Obsidian
    public let file: String?            // an absolute path that can be opened: the original document, or the note itself
    public var id: Int { n }
}

public struct KAAnswer: Decodable, Sendable {
    public let question: String
    public let answer: String?          // nil: no local model answered; the sources are still shown
    public let cited: [Int]
    public let sources: [KASource]
    public let problem: String?
}

public enum KACitations {
    public static let scheme = "arjunask"

    /// "Alex helps [1][2]." -> "Alex helps [\[1\]](arjunask://source/1)[\[2\]](arjunask://source/2)." Numbers with no source stay plain text.
    public static func linked(_ answer: String, count: Int) -> String {
        guard let re = try? NSRegularExpression(pattern: #"\[(\d{1,2})\](?!\()"#) else { return answer }
        let ns = answer as NSString
        var out = "", last = 0
        for m in re.matches(in: answer, range: NSRange(location: 0, length: ns.length)) {
            out += ns.substring(with: NSRange(location: last, length: m.range.location - last))
            let n = Int(ns.substring(with: m.range(at: 1))) ?? 0
            out += (1...max(count, 1)).contains(n) && count > 0 ? "[\\[\(n)\\]](\(scheme)://source/\(n))" : ns.substring(with: m.range)
            last = m.range.location + m.range.length
        }
        return out + ns.substring(from: last)
    }

    /// The source number a tapped citation link points at.
    public static func number(from url: URL) -> Int? {
        guard url.scheme == scheme, url.host == "source" else { return nil }
        return Int(url.lastPathComponent)
    }
}

extension BridgeClient {
    private struct KAAskBody: Encodable { let question: String; let limit: Int }

    /// A local model can take a while to load; the bridge never waits on it longer than five minutes.
    public func knowledgeAsk(_ question: String, limit: Int = 6) async throws -> KAAnswer {
        let req = makeRequest("/v1/knowledge/ask", method: "POST", body: try encoder.encode(KAAskBody(question: question, limit: limit)), timeout: 320)
        let data: Data, resp: URLResponse
        do { (data, resp) = try await session.data(for: req) }
        catch { throw BridgeClient.bridgeError(error) }
        guard let http = resp as? HTTPURLResponse else { throw BridgeError.transport("non-HTTP response") }
        guard (200..<300).contains(http.statusCode) else {
            let msg = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]).flatMap { ($0["detail"] ?? $0["error"]) as? String } ?? "request failed"
            throw BridgeError.http(status: http.statusCode, message: msg)
        }
        do { return try decoder.decode(KAAnswer.self, from: data) }
        catch { throw BridgeError.decoding(String(describing: error)) }
    }
}
