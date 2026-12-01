// SPDX-License-Identifier: AGPL-3.0-only
import AppKit
import Photos
import Vision

/// Knowledge → Photos: the bridge can't use PhotoKit, so before a run the app writes `state/knowledge/photos/index.json` and small thumbnails
/// (512 px JPEG) for photos from the last `days` days. Each row carries Apple's on-device recognition (Vision labels and text in the picture),
/// which is what the knowledge uses when the model can't look at pictures itself. Only photos already on this Mac are read (no iCloud downloads),
/// and nothing leaves the Mac. Rows already exported are kept, so each run only looks at new photos.
enum PhotosExport {
    static let maxNewPerRun = 1500
    nonisolated(unsafe) static var lastProblem: String?

    static var folder: URL {      // AppModel.supportDir + state/knowledge/photos (the bridge reads it there)
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("JarvisOS/state/knowledge/photos", isDirectory: true)
    }

    struct Row: Codable {
        var id: String; var date: Double; var labels: [String]; var text: String; var screenshot: Bool; var thumb: String?
    }
    struct Index: Codable { var exported: Double; var photos: [Row] }

    /// Returns a plain problem to show, or nil when the export worked (or there was nothing new).
    static func run(days: Int) async -> String? {
        let problem = await Task.detached(priority: .utility) { () -> String? in
            let status = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
            guard status == .authorized || status == .limited else {
                return "ArjunOS may not read your photos. Allow it in System Settings → Privacy & Security → Photos, then press Run again."
            }
            do { try export(days: days) } catch { return "Photos couldn't be read: \(error.localizedDescription)" }
            return nil
        }.value
        lastProblem = problem
        return problem
    }

    private static func export(days: Int) throws {
        let fm = FileManager.default
        let thumbs = folder.appendingPathComponent("thumbs", isDirectory: true)
        try fm.createDirectory(at: thumbs, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let indexURL = folder.appendingPathComponent("index.json")
        let since = Date().addingTimeInterval(-Double(days) * 86400)
        var index = (try? JSONDecoder().decode(Index.self, from: Data(contentsOf: indexURL))) ?? Index(exported: 0, photos: [])
        index.photos.removeAll { $0.date < since.timeIntervalSince1970 }                  // outside the window now: forget them and their thumbnails
        let known = Set(index.photos.map(\.id))

        let opts = PHFetchOptions()
        opts.predicate = NSPredicate(format: "mediaType == %d AND creationDate >= %@", PHAssetMediaType.image.rawValue, since as NSDate)
        opts.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
        let assets = PHAsset.fetchAssets(with: opts)
        let request = PHImageRequestOptions()
        request.isSynchronous = true; request.deliveryMode = .highQualityFormat; request.resizeMode = .fast; request.isNetworkAccessAllowed = false

        var added = 0
        assets.enumerateObjects { asset, _, stop in
            guard added < maxNewPerRun else { stop.pointee = true; return }
            let id = asset.localIdentifier
            guard !known.contains(id), let date = asset.creationDate else { return }
            let shot = asset.mediaSubtypes.contains(.photoScreenshot)
            var row = Row(id: id, date: date.timeIntervalSince1970, labels: [], text: "", screenshot: shot, thumb: nil)
            if !shot {
                var image: NSImage?
                PHImageManager.default().requestImage(for: asset, targetSize: CGSize(width: 512, height: 512), contentMode: .aspectFit, options: request) { img, _ in image = img }
                guard let img = image, let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return }   // iCloud-only: skipped
                let name = "thumbs/" + Self.fileName(id) + ".jpg"
                if let jpg = NSBitmapImageRep(cgImage: cg).representation(using: .jpeg, properties: [.compressionFactor: 0.7]) {
                    try? jpg.write(to: folder.appendingPathComponent(name)); row.thumb = name
                }
                (row.labels, row.text) = recognise(cg)
            }
            index.photos.append(row); added += 1
        }
        let keep = Set(index.photos.compactMap(\.thumb).map { ($0 as NSString).lastPathComponent })
        for f in (try? fm.contentsOfDirectory(atPath: thumbs.path)) ?? [] where !keep.contains(f) { try? fm.removeItem(at: thumbs.appendingPathComponent(f)) }
        index.exported = Date().timeIntervalSince1970
        let data = try JSONEncoder().encode(index)
        let tmp = folder.appendingPathComponent(".index.json.tmp")
        try data.write(to: tmp, options: .atomic)
        _ = try fm.replaceItemAt(indexURL, withItemAt: tmp)
    }

    /// Apple's on-device recognition: the confident scene labels and any text in the picture.
    static func recognise(_ cg: CGImage) -> ([String], String) {
        let classify = VNClassifyImageRequest()
        let text = VNRecognizeTextRequest(); text.recognitionLevel = .fast
        try? VNImageRequestHandler(cgImage: cg).perform([classify, text])
        let labels = (classify.results ?? []).filter { $0.confidence >= 0.35 }.prefix(8).map { $0.identifier.replacingOccurrences(of: "_", with: " ") }
        let words = (text.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
        return (Array(labels), String(words.prefix(300)))
    }

    static func fileName(_ id: String) -> String { id.map { $0.isLetter || $0.isNumber ? $0 : "-" }.reduce("") { $0 + String($1) } }
}
