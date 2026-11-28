import AppKit
import PDFKit
import Vision
import JarvisCore

/// Reads scanned PDF pages on this Mac with Apple's text recognition (Vision). Fast, needs no model, and nothing leaves the Mac.
/// Only pages without selectable text are read, up to `maxPages`.
enum ScanReader {
    struct Result: Sendable { var text: String; var pagesTried: Int; var pagesRead: Int; var pagesTotal: Int; var skipped: Int }

    nonisolated static func appleOCR(pdf data: Data, maxPages: Int, maxDimension: CGFloat = 2200) async -> Result? {
        await Task.detached(priority: .userInitiated) { () -> Result? in
            guard let doc = PDFDocument(data: data) else { return nil }
            var blocks: [String] = [], tried = 0, read = 0, skipped = 0
            for i in 0..<doc.pageCount {
                guard let page = doc.page(at: i) else { continue }
                if (page.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines).count >= 40 { continue }      // has real text already
                if tried >= maxPages { skipped += 1; continue }
                tried += 1
                guard let cg = render(page, maxDimension: maxDimension) else { continue }
                let lines = recognize(cg)
                if !lines.isEmpty { read += 1; blocks.append("--- Page \(i + 1) (read from the scan) ---\n" + lines.joined(separator: "\n")) }
            }
            return Result(text: blocks.joined(separator: "\n\n"), pagesTried: tried, pagesRead: read, pagesTotal: doc.pageCount, skipped: skipped)
        }.value
    }

    /// Text recognised in a picture (empty when there is none). For models that can't see pictures.
    nonisolated static func imageOCR(_ data: Data) async -> String {
        await Task.detached(priority: .utility) { () -> String in
            guard let img = NSImage(data: data) else { return "" }
            var rect = CGRect(origin: .zero, size: img.size)
            guard let cg = img.cgImage(forProposedRect: &rect, context: nil, hints: nil) else { return "" }
            return recognize(cg).joined(separator: "\n")
        }.value
    }

    /// The first pages of a PDF as JPEGs (base64), for models that can see pictures.
    nonisolated static func pageImages(pdf data: Data, max: Int = 4, maxDimension: CGFloat = 1400) async -> [String] {
        await Task.detached(priority: .utility) { () -> [String] in
            guard let doc = PDFDocument(data: data) else { return [] }
            var out: [String] = []
            for i in 0..<min(doc.pageCount, max) {
                guard let page = doc.page(at: i), let cg = render(page, maxDimension: maxDimension) else { continue }
                let rep = NSBitmapImageRep(cgImage: cg)
                if let jpg = rep.representation(using: .jpeg, properties: [.compressionFactor: 0.7]) { out.append(jpg.base64EncodedString()) }
            }
            return out
        }.value
    }

    nonisolated private static func render(_ page: PDFPage, maxDimension: CGFloat) -> CGImage? {
        let box = page.bounds(for: .mediaBox)
        let scale = maxDimension / max(box.width, box.height, 1)
        let img = page.thumbnail(of: CGSize(width: box.width * scale, height: box.height * scale), for: .mediaBox)
        var rect = CGRect(origin: .zero, size: img.size)
        return img.cgImage(forProposedRect: &rect, context: nil, hints: nil)
    }

    nonisolated private static func recognize(_ image: CGImage) -> [String] {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = true
        if #available(macOS 13.0, *) { request.automaticallyDetectsLanguage = true }
        do { try VNImageRequestHandler(cgImage: image, options: [:]).perform([request]) } catch { return [] }
        let obs = (request.results ?? []).sorted { ($0.boundingBox.maxY, -$0.boundingBox.minX) > ($1.boundingBox.maxY, -$1.boundingBox.minX) }   // top to bottom
        return obs.compactMap { o in
            guard let c = o.topCandidates(1).first, c.confidence > 0.3 else { return nil }
            let t = c.string.trimmingCharacters(in: .whitespaces)
            return t.isEmpty ? nil : t
        }
    }
}
