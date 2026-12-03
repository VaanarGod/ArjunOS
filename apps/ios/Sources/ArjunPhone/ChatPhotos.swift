// SPDX-License-Identifier: Apache-2.0
import SwiftUI
import PhotosUI
import Vision
import JarvisCore

extension PhotoAttach {
    /// A photo for the Mac, plus the text read from it on this iPhone (Vision), so a Mac model that can't see pictures still
    /// gets something useful ("Read as text", like the Mac app).
    static func read(_ image: UIImage) async -> Attachment? {
        guard var a = attachment(image) else { return nil }
        let text = await recognizeText(image)
        if !text.isEmpty { a.text = String(text.prefix(8000)) }
        return a
    }

    static func recognizeText(_ image: UIImage) async -> String {
        guard let cg = image.cgImage else { return "" }
        return await Task.detached(priority: .userInitiated) {
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = .accurate; req.usesLanguageCorrection = true
            try? VNImageRequestHandler(cgImage: cg, orientation: .init(image.imageOrientation)).perform([req])
            return (req.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
        }.value
    }
}

extension CGImagePropertyOrientation {
    init(_ o: UIImage.Orientation) {
        switch o {
        case .up: self = .up; case .down: self = .down; case .left: self = .left; case .right: self = .right
        case .upMirrored: self = .upMirrored; case .downMirrored: self = .downMirrored
        case .leftMirrored: self = .leftMirrored; case .rightMirrored: self = .rightMirrored
        @unknown default: self = .up
        }
    }
}

/// The chat composer's photo button: take a photo or pick from the library; the photos go with the next message.
struct ChatPhotoButton: View {
    @Environment(PhoneModel.self) private var model
    @State private var picked: [PhotosPickerItem] = []
    @State private var showLibrary = false
    @State private var showCamera = false
    @State private var reading = 0
    var body: some View {
        Menu {
            Button { showCamera = true } label: { Label("Take photo", systemImage: "camera") }
                .disabled(!UIImagePickerController.isSourceTypeAvailable(.camera))
            Button { showLibrary = true } label: { Label("Choose from library", systemImage: "photo.on.rectangle") }
        } label: {
            Group {
                if reading > 0 { ProgressView() } else { Image(systemName: model.pendingPhotos.isEmpty ? "photo.badge.plus" : "photo.fill") }
            }
            .font(.title2).foregroundStyle(model.pendingPhotos.isEmpty ? PhoneTheme.muted : PhoneTheme.accent).frame(width: 30, height: 30)
        }
        .disabled(model.pendingPhotos.count >= CompanionClient.maxImages || model.streaming)
        .accessibilityLabel("Add a photo")
        .photosPicker(isPresented: $showLibrary, selection: $picked, maxSelectionCount: max(1, CompanionClient.maxImages - model.pendingPhotos.count), matching: .images)
        .onChange(of: picked) { _, items in
            guard !items.isEmpty else { return }
            picked = []
            Task { for it in items { if let d = try? await it.loadTransferable(type: Data.self), let img = UIImage(data: d) { await add(img) } } }
        }
        .fullScreenCover(isPresented: $showCamera) { CameraPicker { img in showCamera = false; if let img { Task { await add(img) } } }.ignoresSafeArea() }
    }
    private func add(_ img: UIImage) async {
        guard model.pendingPhotos.count < CompanionClient.maxImages else { return }
        reading += 1; defer { reading -= 1 }
        guard let a = await PhotoAttach.read(img) else { model.error = "That photo couldn't be read."; return }
        withAnimation(PhoneTheme.spring) { model.pendingPhotos.append(a) }
    }
}

/// Photos waiting to go with the next chat message.
struct PendingPhotoStrip: View {
    @Environment(PhoneModel.self) private var model
    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(model.pendingPhotos) { a in
                    if let b = a.imageBase64, let d = Data(base64Encoded: b), let img = UIImage(data: d) {
                        Image(uiImage: img).resizable().scaledToFill().frame(width: 56, height: 56).clipShape(RoundedRectangle(cornerRadius: 10))
                            .overlay(alignment: .topTrailing) {
                                Button { model.pendingPhotos.removeAll { $0.id == a.id } } label: {
                                    Image(systemName: "xmark.circle.fill").font(.callout).foregroundStyle(.white, .black.opacity(0.6))
                                }.offset(x: 5, y: -5).accessibilityLabel("Remove photo")
                            }
                    }
                }
            }
            .padding(.horizontal, 14).padding(.top, 10)
        }
        .transition(.move(edge: .bottom).combined(with: .opacity))
    }
}
