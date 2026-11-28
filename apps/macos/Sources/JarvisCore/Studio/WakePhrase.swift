// SPDX-License-Identifier: Apache-2.0
// Copied/adapted from Dodaios dodaios/speech/wake_phrase.py (WakeMatcher: fuzzy token-window match of a noisy transcript,
// length-aware ratio for short names, a known prefix such as "hey" is REQUIRED when the configured phrase has one) and
// dodaios/core/wake_constants.py (WAKE_PREFIXES, normalize_phrase_for_match, phrase_core_for_match, sound_fold).
// Apache-2.0, see NOTICE. Python's difflib.SequenceMatcher ratio is replaced by a normalised edit-distance ratio.
import Foundation

/// Matches a custom wake phrase ("Hey Nova") in on-device speech-recognition transcripts.
public struct WakePhraseMatcher: Sendable, Equatable {
    public static let prefixes: Set<String> = ["hey", "hi", "ok", "okay", "hello", "hallo", "yo", "hej"]
    public let phrase: String
    let core: [String]
    let requirePrefix: Bool
    let ratio: Double

    public init(_ phrase: String, ratio: Double = 0.8) {
        self.phrase = phrase
        let tokens = Self.normalize(phrase)
        var c = tokens
        while let f = c.first, Self.prefixes.contains(f) { c.removeFirst() }
        if c.isEmpty { c = tokens }
        core = c.map(Self.soundFold)
        requirePrefix = c.count < tokens.count
        self.ratio = ratio
    }

    public var isValid: Bool { !core.isEmpty && core.joined().count >= 3 }

    /// The matched words, or nil. Never throws.
    public func match(_ transcript: String) -> String? {
        let orig = Self.normalize(transcript)
        let folded = orig.map(Self.soundFold)
        let n = core.count
        guard n > 0, folded.count >= n else { return nil }
        for i in 0...(folded.count - n) {
            let window = Array(folded[i..<(i + n)])
            guard zip(core, window).allSatisfy({ Self.similarity($0, $1) >= effectiveRatio($0) }) else { continue }
            if requirePrefix {
                guard i > 0, isPrefix(folded[i - 1]) else { continue }
                return orig[(i - 1)..<(i + n)].joined(separator: " ")
            }
            return orig[i..<(i + n)].joined(separator: " ")
        }
        return nil
    }

    /// The words spoken after the wake phrase in the same transcript ("hey nova what's the time" -> "what's the time").
    public func remainder(_ transcript: String) -> String? {
        guard let hit = match(transcript) else { return nil }
        let lower = transcript.lowercased()
        let words = hit.split(separator: " ").map(String.init)
        guard let last = words.last, let r = lower.range(of: last, options: .backwards) else { return nil }
        let rest = transcript[r.upperBound...].trimmingCharacters(in: .whitespacesAndNewlines.union(.punctuationCharacters))
        return rest.isEmpty ? nil : rest
    }

    func effectiveRatio(_ token: String) -> Double {
        let n = token.count
        if n >= 6 { return ratio }
        let oneSub = n > 0 ? Double(n - 1) / Double(n) : 1
        return min(ratio, max(0.6, oneSub - 0.01))
    }

    func isPrefix(_ t: String) -> Bool { Self.prefixes.map(Self.soundFold).contains { Self.similarity($0, t) >= effectiveRatio($0) } }

    public static func normalize(_ s: String) -> [String] {
        let folded = s.folding(options: [.diacriticInsensitive, .caseInsensitive], locale: .init(identifier: "en_US_POSIX")).replacingOccurrences(of: "ß", with: "ss").lowercased()
        let cleaned = folded.unicodeScalars.map { CharacterSet.alphanumerics.contains($0) && $0.isASCII ? Character($0) : " " }
        return String(cleaned).split(separator: " ").map(String.init)
    }

    public static func soundFold(_ token: String) -> String {
        var t = token.replacingOccurrences(of: "ph", with: "f").replacingOccurrences(of: "ck", with: "k")
        t = t.replacingOccurrences(of: "c", with: "k").replacingOccurrences(of: "y", with: "i")
        var out = ""
        for ch in t where out.last != ch { out.append(ch) }
        return out
    }

    /// 1 − Levenshtein distance / longer length (close to difflib's ratio for single words).
    public static func similarity(_ a: String, _ b: String) -> Double {
        let x = Array(a), y = Array(b)
        if x.isEmpty && y.isEmpty { return 1 }
        var prev = Array(0...y.count)
        for i in 1...max(1, x.count) where !x.isEmpty {
            var cur = [i] + Array(repeating: 0, count: y.count)
            for j in stride(from: 1, through: y.count, by: 1) {
                cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x[i - 1] == y[j - 1] ? 0 : 1))
            }
            prev = cur
        }
        let d = x.isEmpty ? y.count : prev[y.count]
        return 1 - Double(d) / Double(max(x.count, y.count))
    }
}

/// When a hands-free turn ends: the user stopped talking, or said a stop word.
public enum HandsFreeRules {
    public static let stopPhrases = ["stop listening", "goodbye", "that's all", "thats all", "end conversation"]
    public static func isStop(_ text: String) -> Bool {
        let t = WakePhraseMatcher.normalize(text).joined(separator: " ")
        return stopPhrases.contains { t == $0 || t.hasSuffix(" " + $0) }
    }
}
