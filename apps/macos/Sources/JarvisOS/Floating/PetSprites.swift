import SwiftUI
import AppKit
import ImageIO
import CoreImage
import JarvisCore

/// A Codex pet decoded into animation frames.
///
/// Speed: the sheet is decoded ONCE into a plain bitmap and every frame is a crop of that bitmap. (Cropping the
/// image ImageIO hands back keeps it lazy, so each crop re-decoded the whole 1536 x 1872 WebP: ~40 ms per frame,
/// ~3 s per pet, close to a minute for a folder of pets, and a stall on the main thread for every animation frame.)
/// Quality: when the pet is drawn larger than the sheet's pixels, frames are re-sampled once with Lanczos plus a light
/// sharpen at the exact on-screen pixel size (see `scaledFrames`), instead of being stretched by the GPU every frame.
final class PetSprite: @unchecked Sendable {
    let info: CodexPetInfo
    private let frames: [CodexPetState: [CGImage]]
    /// Height of one frame in the sheet, in pixels.
    let cellHeight: Int

    private let lock = NSLock()
    private var scaled: [String: [CGImage]] = [:]
    private var scaledOrder: [String] = []
    private static let maxScaledStates = 4                       // a few states at one size: a handful of MB, not the whole sheet

    private init(info: CodexPetInfo, frames: [CodexPetState: [CGImage]], cellHeight: Int) {
        self.info = info; self.frames = frames; self.cellHeight = cellHeight
    }

    /// The frames for a state; a state the pet does not have falls back to its idle animation.
    func frames(for state: CodexPetState) -> [CGImage] { frames[state] ?? frames[.idle] ?? [] }
    var thumbnail: CGImage? { frames[.idle]?.first }

    static func load(_ info: CodexPetInfo) -> PetSprite? {
        guard let bitmap = decode(info.spritesheet),
              let cell = CodexPetAtlas.cellSize(sheetWidth: bitmap.width, sheetHeight: bitmap.height) else { return nil }
        var all: [CodexPetState: [CGImage]] = [:]
        for state in CodexPetState.allCases {
            var list: [CGImage] = []
            for index in 0..<state.frameCount {
                let rect = CodexPetAtlas.cellRect(state: state, frame: index, cell: cell)
                guard !bitmap.isBlank(rect), let frame = bitmap.image.cropping(to: rect) else { break }
                list.append(frame)
            }
            if !list.isEmpty { all[state] = list }
        }
        guard all[.idle] != nil else { return nil }
        return PetSprite(info: info, frames: all, cellHeight: Int(cell.height))
    }

    /// Just the first idle frame, copied out so the full sheet can be freed. Used for the cards in Settings.
    static func loadThumbnail(_ info: CodexPetInfo) -> CGImage? {
        guard let bitmap = decode(info.spritesheet),
              let cell = CodexPetAtlas.cellSize(sheetWidth: bitmap.width, sheetHeight: bitmap.height) else { return nil }
        let rect = CodexPetAtlas.cellRect(state: .idle, frame: 0, cell: cell)
        guard !bitmap.isBlank(rect), let crop = bitmap.image.cropping(to: rect) else { return nil }
        let w = crop.width, h = crop.height
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: Self.colorSpace,
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return crop }
        ctx.draw(crop, in: CGRect(x: 0, y: 0, width: w, height: h))
        return ctx.makeImage() ?? crop
    }

    // MARK: High-quality scaling

    /// Frames already re-sampled for this pixel height, or nil. Cheap; safe from any thread.
    func cachedScaledFrames(for state: CodexPetState, pixelHeight: Int) -> [CGImage]? {
        lock.lock(); defer { lock.unlock() }
        return scaled[Self.key(state, pixelHeight)]
    }

    /// Re-samples a state's frames to `pixelHeight` (Lanczos + light unsharp mask). Slow-ish (tens of ms): call off the main thread.
    func scaledFrames(for state: CodexPetState, pixelHeight: Int) -> [CGImage] {
        if let hit = cachedScaledFrames(for: state, pixelHeight: pixelHeight) { return hit }
        let source = frames(for: state)
        let factor = Double(pixelHeight) / Double(max(cellHeight, 1))
        let out = source.map { Self.resample($0, factor: factor) ?? $0 }
        let key = Self.key(state, pixelHeight)
        lock.lock()
        scaled[key] = out
        scaledOrder.removeAll { $0 == key }; scaledOrder.append(key)
        while scaledOrder.count > Self.maxScaledStates { scaled[scaledOrder.removeFirst()] = nil }
        lock.unlock()
        return out
    }

    private static func key(_ state: CodexPetState, _ h: Int) -> String { "\(state.rawValue)@\(h)" }

    private static let colorSpace = CGColorSpace(name: CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
    private static let ciContext = CIContext(options: [.cacheIntermediates: false, .workingColorSpace: colorSpace])

    private static func resample(_ image: CGImage, factor: Double) -> CGImage? {
        let w = Int((Double(image.width) * factor).rounded()), h = Int((Double(image.height) * factor).rounded())
        guard w > 0, h > 0 else { return nil }
        var ci = CIImage(cgImage: image)
            .applyingFilter("CILanczosScaleTransform", parameters: [kCIInputScaleKey: factor, kCIInputAspectRatioKey: 1.0])
        ci = ci.applyingFilter("CIUnsharpMask", parameters: [kCIInputRadiusKey: 1.2 * min(factor, 2.5), kCIInputIntensityKey: 0.45])
        return ciContext.createCGImage(ci, from: CGRect(x: 0, y: 0, width: w, height: h), format: .RGBA8, colorSpace: colorSpace)
    }

    // MARK: Decoding

    /// The whole sheet drawn once into memory we own, so crops and blank checks read pixels directly.
    private struct Bitmap {
        let image: CGImage
        let data: Data
        let width: Int, height: Int, bytesPerRow: Int

        /// True when a cell has no visible pixels (an unused cell at the end of a row). Samples every other pixel.
        func isBlank(_ rect: CGRect) -> Bool {
            let x0 = max(0, Int(rect.minX)), x1 = min(width, Int(rect.maxX))
            let y0 = max(0, Int(rect.minY)), y1 = min(height, Int(rect.maxY))
            return data.withUnsafeBytes { raw -> Bool in
                let p = raw.bindMemory(to: UInt8.self)
                for y in stride(from: y0, to: y1, by: 2) {
                    var i = y * bytesPerRow + x0 * 4 + 3
                    for _ in stride(from: x0, to: x1, by: 2) { if p[i] > 8 { return false }; i += 8 }
                }
                return true
            }
        }
    }

    private static func decode(_ url: URL) -> Bitmap? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let sheet = CGImageSourceCreateImageAtIndex(source, 0, [kCGImageSourceShouldCache: false] as CFDictionary) else { return nil }
        let w = sheet.width, h = sheet.height, bpr = w * 4
        guard w > 0, h > 0, w * h <= 64_000_000 else { return nil }
        var data = Data(count: bpr * h)
        let drawn: Bool = data.withUnsafeMutableBytes { raw in
            guard let ctx = CGContext(data: raw.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: bpr, space: colorSpace,
                                      bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return false }
            ctx.draw(sheet, in: CGRect(x: 0, y: 0, width: w, height: h))
            return true
        }
        guard drawn else { return nil }
        guard let provider = CGDataProvider(data: data as CFData),
              let image = CGImage(width: w, height: h, bitsPerComponent: 8, bitsPerPixel: 32, bytesPerRow: bpr, space: colorSpace,
                                  bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue), provider: provider,
                                  decode: nil, shouldInterpolate: true, intent: .defaultIntent) else { return nil }
        return Bitmap(image: image, data: data, width: w, height: h, bytesPerRow: bpr)
    }
}

/// Plays one animation of a pet. Draws a still frame when motion is reduced.
/// Give `pointHeight` (the height it is drawn at) to get frames re-sampled sharply for that size once they are ready;
/// until then, and whenever the size is still changing, the sheet's own frames are drawn with high-quality filtering.
struct PetSpriteView: View {
    let sprite: PetSprite
    let state: CodexPetState
    var animate = true
    var pointHeight: CGFloat? = nil

    @Environment(\.displayScale) private var displayScale
    @State private var sharp: (key: String, frames: [CGImage])?

    private var targetPixels: Int? {
        guard let h = pointHeight else { return nil }
        let px = Int((h * displayScale).rounded())
        return px > Int(Double(sprite.cellHeight) * 1.1) ? px : nil        // only worth it when enlarging
    }
    private var key: String { "\(state.rawValue)@\(targetPixels ?? 0)" }

    var body: some View {
        let frames = currentFrames
        Group {
            if frames.isEmpty {
                Color.clear
            } else if animate && frames.count > 1 {
                TimelineView(.periodic(from: Date(), by: 1.0 / state.framesPerSecond)) { context in
                    let index = Int(context.date.timeIntervalSinceReferenceDate * state.framesPerSecond) % frames.count
                    frameView(frames[index])
                }
            } else {
                frameView(frames[0])
            }
        }
        .task(id: key) { await prepareSharpFrames() }
    }

    private var currentFrames: [CGImage] {
        if let sharp, sharp.key == key { return sharp.frames }
        return sprite.frames(for: state)
    }

    private func prepareSharpFrames() async {
        guard let px = targetPixels else { sharp = nil; return }
        let state = self.state, sprite = self.sprite, key = self.key
        if let hit = sprite.cachedScaledFrames(for: state, pixelHeight: px) { sharp = (key, hit); return }
        try? await Task.sleep(for: .milliseconds(250))                 // wait for a size slider to settle
        guard !Task.isCancelled else { return }
        let frames = await Task.detached(priority: .utility) { sprite.scaledFrames(for: state, pixelHeight: px) }.value
        guard !Task.isCancelled else { return }
        sharp = (key, frames)
    }

    private func frameView(_ image: CGImage) -> some View {
        Image(decorative: image, scale: 1).resizable().interpolation(.high).antialiased(true).scaledToFit()
    }
}

enum PetInstallError: LocalizedError {
    case unreadable, notAPet, tooBig, extractFailed(String)
    var errorDescription: String? {
        switch self {
        case .unreadable: "That file or folder couldn't be read."
        case .notAPet: "That isn't a Codex pet. A pet is a folder with a pet.json and a spritesheet (an 8 by 9 grid of frames), or a .zip of one."
        case .tooBig: "That pet is too large."
        case .extractFailed(let m): "The zip couldn't be opened: \(m)"
        }
    }
}

/// The pets available to the app: this app's own folder, plus Codex's (`~/.codex/pets`).
@MainActor @Observable
final class PetLibraryModel {
    private(set) var pets: [CodexPetInfo] = []
    private(set) var skipped: [String] = []
    var lastError: String?

    /// Card pictures for Settings, decoded in the background (one small frame per pet, not the whole sheet).
    private(set) var thumbnails: [String: CGImage] = [:]
    private(set) var thumbnailFailed: Set<String> = []

    @ObservationIgnored private var cache: [String: PetSprite] = [:]
    @ObservationIgnored private var failed: Set<String> = []
    @ObservationIgnored private var thumbnailsLoading: Set<String> = []

    static var appSupport: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!.appendingPathComponent("JarvisOS", isDirectory: true)
    }
    var directories: [(url: URL, source: CodexPetInfo.Source)] {
        PetLibrary.searchDirectories(home: FileManager.default.homeDirectoryForCurrentUser, appSupport: Self.appSupport, environment: ProcessInfo.processInfo.environment)
    }
    var appPetsDirectory: URL { directories[0].url }

    func rescan() {
        try? FileManager.default.createDirectory(at: appPetsDirectory, withIntermediateDirectories: true)        // somewhere to drop pets, even before you have any
        let result = PetLibrary.scan(directories)
        if result.pets != pets { pets = result.pets }
        if result.skipped != skipped { skipped = result.skipped }
        // Keep what is already decoded for pets that are still there (a rescan used to throw it all away and decode every sheet again).
        let paths = Set(result.pets.map(\.spritesheet.path))
        cache = cache.filter { paths.contains($0.key) }
        failed = failed.filter { paths.contains($0) }
        thumbnails = thumbnails.filter { paths.contains($0.key) }
        thumbnailFailed = thumbnailFailed.filter { paths.contains($0) }
    }

    /// The Settings card picture for a pet: cached, or nil while it loads in the background (or when the sheet can't be read).
    func thumbnail(for info: CodexPetInfo) -> CGImage? {
        let key = info.spritesheet.path
        if let hit = thumbnails[key] { return hit }
        if let sprite = cache[key] { return sprite.thumbnail }
        guard !thumbnailFailed.contains(key), !thumbnailsLoading.contains(key) else { return nil }
        thumbnailsLoading.insert(key)
        Task { [weak self] in
            let image = await Task.detached(priority: .userInitiated) { PetSprite.loadThumbnail(info) }.value
            guard let self else { return }
            self.thumbnailsLoading.remove(key)
            if let image { self.thumbnails[key] = image } else { self.thumbnailFailed.insert(key) }
        }
        return nil
    }
    func thumbnailUnreadable(_ info: CodexPetInfo) -> Bool { thumbnailFailed.contains(info.spritesheet.path) }

    /// The decoded pet for an id, or nil (no id, not installed, or its sheet is unusable). Cheap to call while drawing.
    func sprite(for id: String?) -> PetSprite? {
        guard let info = PetLibrary.pet(withID: id, in: pets) else { return nil }
        let key = info.spritesheet.path
        if let hit = cache[key] { return hit }
        if failed.contains(key) { return nil }
        guard let loaded = PetSprite.load(info) else { failed.insert(key); return nil }
        cache[key] = loaded
        return loaded
    }

    /// Shows the app's pets folder in Finder, creating it first so there is somewhere to drop pets.
    func revealFolder() {
        try? FileManager.default.createDirectory(at: appPetsDirectory, withIntermediateDirectories: true)
        NSWorkspace.shared.activateFileViewerSelecting([appPetsDirectory])
    }

    /// Installs a pet from a folder or a .zip into the app's pets folder.
    func install(from url: URL) async throws -> CodexPetInfo {
        let destination = appPetsDirectory
        let info = try await Task.detached(priority: .userInitiated) { try Self.installSync(url, into: destination) }.value
        rescan()
        return info
    }

    nonisolated private static func installSync(_ url: URL, into destination: URL) throws -> CodexPetInfo {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: url.path, isDirectory: &isDir) else { throw PetInstallError.unreadable }
        let scratch = fm.temporaryDirectory.appendingPathComponent("arjunos-pet-" + UUID().uuidString, isDirectory: true)
        try fm.createDirectory(at: scratch, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: scratch) }

        var searchRoot = url
        if !isDir.boolValue {
            guard url.pathExtension.lowercased() == "zip" else { throw PetInstallError.notAPet }
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
            p.arguments = ["-x", "-k", url.path, scratch.path]
            let err = Pipe(); p.standardError = err; p.standardOutput = Pipe()
            do { try p.run() } catch { throw PetInstallError.extractFailed(error.localizedDescription) }
            p.waitUntilExit()
            guard p.terminationStatus == 0 else {
                throw PetInstallError.extractFailed(String(data: err.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "unknown error")
            }
            try sanitizeExtracted(scratch)
            searchRoot = scratch
        }
        guard let folder = findPetFolder(in: searchRoot, depth: 2), let info = PetLibrary.load(folder: folder, source: .app) else { throw PetInstallError.notAPet }

        try fm.createDirectory(at: destination, withIntermediateDirectories: true)
        let target = destination.appendingPathComponent(info.id, isDirectory: true)
        if fm.fileExists(atPath: target.path) { try fm.removeItem(at: target) }
        try fm.copyItem(at: folder, to: target)
        guard let installed = PetLibrary.load(folder: target, source: .app) else { try? fm.removeItem(at: target); throw PetInstallError.notAPet }
        return installed
    }

    /// After unzipping: refuse a zip that expands to something huge, and delete any links (a link could point outside the pet's folder).
    nonisolated private static func sanitizeExtracted(_ root: URL) throws {
        let fm = FileManager.default
        guard let walker = fm.enumerator(at: root, includingPropertiesForKeys: [.isSymbolicLinkKey, .fileSizeKey], options: []) else { return }
        var total = 0
        for case let item as URL in walker {
            let values = try? item.resourceValues(forKeys: [.isSymbolicLinkKey, .fileSizeKey])
            if values?.isSymbolicLink == true { try? fm.removeItem(at: item); continue }
            total += values?.fileSize ?? 0
            if total > 80 * 1024 * 1024 { throw PetInstallError.tooBig }
        }
    }

    /// The folder holding pet.json: the root itself or a folder up to `depth` levels down (ignoring macOS's __MACOSX clutter).
    nonisolated private static func findPetFolder(in root: URL, depth: Int) -> URL? {
        let fm = FileManager.default
        if fm.fileExists(atPath: root.appendingPathComponent("pet.json").path) { return root }
        guard depth > 0, let entries = try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: [.isDirectoryKey], options: [.skipsHiddenFiles]) else { return nil }
        for entry in entries where entry.lastPathComponent != "__MACOSX" {
            if (try? entry.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true, let found = findPetFolder(in: entry, depth: depth - 1) { return found }
        }
        return nil
    }
}
