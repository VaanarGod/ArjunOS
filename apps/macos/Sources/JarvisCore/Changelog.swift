import Foundation

/// Reads CHANGELOG.md ("## [0.2.0] - 2026-11-30" sections) for Settings → About → Update log.
public enum Changelog {
    public struct Release: Sendable, Equatable, Identifiable {
        public var version: String        // "0.2.0" or "Unreleased"
        public var date: String?
        public var notes: String          // Markdown: "### Added" headings and "- " items
        public var id: String { version }
    }

    public static func parse(_ text: String) -> [Release] {
        var out: [Release] = [], cur: Release?, body: [String] = []
        func close() { if var c = cur { c.notes = body.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines); if !c.notes.isEmpty { out.append(c) } } }
        for line in text.components(separatedBy: "\n") {
            if line.hasPrefix("## ["), let end = line.firstIndex(of: "]") {
                close(); body = []
                let v = String(line[line.index(line.startIndex, offsetBy: 4)..<end])
                let rest = line[line.index(after: end)...].trimmingCharacters(in: .whitespaces)
                cur = Release(version: v, date: rest.hasPrefix("-") ? rest.dropFirst().trimmingCharacters(in: .whitespaces) : nil, notes: "")
            } else if cur != nil { body.append(line) }
        }
        close()
        return out
    }

    /// The copy package.sh puts in the app; development builds read the repo's file.
    public static func load(bundle: Bundle = .main, repoFile: String = #filePath) -> [Release] {
        var url = bundle.url(forResource: "CHANGELOG", withExtension: "md")
        if url == nil {
            var u = URL(fileURLWithPath: repoFile)
            for _ in 0..<5 { u.deleteLastPathComponent() }          // Sources/JarvisCore/Changelog.swift → repo root
            let f = u.appendingPathComponent("CHANGELOG.md")
            if FileManager.default.fileExists(atPath: f.path) { url = f }
        }
        guard let url, let text = try? String(contentsOf: url, encoding: .utf8) else { return [] }
        return parse(text)
    }
}
