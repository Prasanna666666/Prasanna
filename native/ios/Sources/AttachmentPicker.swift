import SwiftUI
import PhotosUI
import Photos
import UniformTypeIdentifiers
import CoreTransferable
import UIKit
import ImageIO

enum MobileAttachmentError: LocalizedError {
    case empty, tooLarge, unreadable, unsupported
    var errorDescription: String? {
        switch self {
        case .empty: return "The selected file is empty."
        case .tooLarge: return "Choose a file up to 20 MB."
        case .unreadable: return "Atlas could not read this selected file."
        case .unsupported: return "This selected file type cannot be previewed."
        }
    }
}

/// One explicit owner selection, held in memory only. There is no attachment
/// upload route qualified for a paired iOS device; the composer does not
/// silently send a text-only request while this attachment is staged.
struct MobileAttachment: Sendable {
    static let maximum = 20 * 1024 * 1024
    let name: String
    let data: Data
    let isImage: Bool

    init(name: String, data: Data, isImage: Bool) throws {
        guard !data.isEmpty else { throw MobileAttachmentError.empty }
        guard data.count <= Self.maximum else { throw MobileAttachmentError.tooLarge }
        self.name = name
        self.data = data
        self.isImage = isImage
    }

    static func readSelected(_ url: URL, image: Bool? = nil, displayName: String? = nil) throws -> MobileAttachment {
        let accessible = url.startAccessingSecurityScopedResource()
        defer { if accessible { url.stopAccessingSecurityScopedResource() } }
        let values = try url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey, .contentTypeKey])
        guard values.isRegularFile == true else { throw MobileAttachmentError.unsupported }
        if let size = values.fileSize, size > maximum { throw MobileAttachmentError.tooLarge }
        let type = values.contentType
        let allowed = type.map { $0.conforms(to: .image) || $0.conforms(to: .pdf) || $0.conforms(to: .plainText) || $0.conforms(to: .commaSeparatedText) } ?? false
        guard image == true || allowed else { throw MobileAttachmentError.unsupported }
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        let data = try handle.read(upToCount: maximum + 1) ?? Data()
        if let size = values.fileSize, data.count != size { throw MobileAttachmentError.unreadable }
        return try MobileAttachment(name: displayName ?? url.lastPathComponent, data: data, isImage: image ?? (type?.conforms(to: .image) == true))
    }

    /// Decode only a small bounded thumbnail; no photo is saved or searched.
    var thumbnail: UIImage? {
        guard isImage, let source = CGImageSourceCreateWithData(data as CFData, [kCGImageSourceShouldCache: false] as CFDictionary),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceThumbnailMaxPixelSize: 480,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceShouldCache: false
              ] as CFDictionary) else { return nil }
        return UIImage(cgImage: image)
    }
}

struct SelectedMobilePhoto: Transferable {
    let attachment: MobileAttachment
    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(importedContentType: .image) { received in
            SelectedMobilePhoto(attachment: try MobileAttachment.readSelected(received.file, image: true, displayName: "Selected photo"))
        }
    }
}

@MainActor
struct MobileAttachmentControls: View {
    @ObservedObject var state: MobileState
    @State private var showFiles = false
    @State private var showCamera = false
    @State private var showPhotos = false
    @State private var selectedPhoto: PhotosPickerItem?
    @State private var selectionEpoch = UUID()

    var body: some View {
        HStack(spacing: 0) {
        Menu {
            Button { showFiles = true } label: { Label("Choose file", systemImage: "doc") }
            Button { showPhotos = true } label: { Label("Choose photo", systemImage: "photo") }
        } label: {
            Image(systemName: "plus.circle").font(.title2)
                .frame(minWidth: 44, minHeight: 44)
                .accessibilityLabel("Add attachment")
        }
        // NA-61: camera is an icon-only button in the Ask field, not a labelled menu item.
        Button { showCamera = true } label: {
            Image(systemName: "camera").font(.title2)
                .frame(minWidth: 44, minHeight: 44)
        }
        .accessibilityLabel("Take photo")
        .disabled(!UIImagePickerController.isSourceTypeAvailable(.camera))
        }
        .photosPicker(isPresented: $showPhotos, selection: $selectedPhoto, matching: .images, photoLibrary: .shared())
        .fileImporter(isPresented: $showFiles, allowedContentTypes: [.image, .pdf, .plainText, .commaSeparatedText]) { result in
            switch result {
            case .success(let url):
                do { replace(try MobileAttachment.readSelected(url)) }
                catch { state.attachmentNotice = error.localizedDescription }
            case .failure(let error): state.attachmentNotice = error.localizedDescription
            }
        }
        .onChange(of: selectedPhoto) { _, item in
            guard let item else { return }
            let attempt = UUID(); selectionEpoch = attempt
            Task {
                do {
                    let result = try await item.loadTransferable(type: SelectedMobilePhoto.self)
                    guard selectionEpoch == attempt else { return }
                    if let result { replace(result.attachment) }
                    else { state.attachmentNotice = "This photo could not be read." }
                } catch {
                    if selectionEpoch == attempt { state.attachmentNotice = "The selected photo could not be previewed within the file limit." }
                }
                selectedPhoto = nil
            }
        }
        .fullScreenCover(isPresented: $showCamera) {
            MobileCameraCapture { result in
                showCamera = false
                switch result {
                case .success(let picked): replace(picked)
                case .failure(let error): state.attachmentNotice = error.localizedDescription
                }
            } cancelled: { showCamera = false }
        }
    }

    private func replace(_ picked: MobileAttachment) {
        selectionEpoch = UUID()
        state.attachment = picked
        state.attachmentNotice = nil
    }
}

@MainActor
struct MobileAttachmentPreview: View {
    @ObservedObject var state: MobileState
    var body: some View {
        if let attachment = state.attachment {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    if let image = attachment.thumbnail {
                        Image(uiImage: image).resizable().scaledToFit().frame(width: 48, height: 48)
                            .accessibilityLabel("Selected photo preview")
                    } else {
                        Image(systemName: attachment.isImage ? "photo" : "doc").font(.title2)
                    }
                    VStack(alignment: .leading) {
                        Text(attachment.name).lineLimit(1).font(.subheadline.weight(.semibold))
                        Text(ByteCountFormatter.string(fromByteCount: Int64(attachment.data.count), countStyle: .file))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Remove", systemImage: "xmark.circle") {
                        state.attachment = nil
                        state.attachmentNotice = nil
                    }
                    .labelStyle(.iconOnly)
                    .accessibilityLabel("Remove selected attachment")
                    .frame(minWidth: 44, minHeight: 44)
                }
                Text("Selected locally only. This paired-device build has no qualified attachment question route. Remove the attachment to send text.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            .padding(10)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
        }
        if let notice = state.attachmentNotice {
            Text(notice).font(.caption).foregroundStyle(.secondary)
        }
    }
}

@MainActor
struct MobileCameraCapture: UIViewControllerRepresentable {
    let completed: (Result<MobileAttachment, Error>) -> Void
    let cancelled: () -> Void
    func makeCoordinator() -> Coordinator { Coordinator(owner: self) }
    func makeUIViewController(context: Context) -> UIViewController {
        guard UIImagePickerController.isSourceTypeAvailable(.camera) else {
            DispatchQueue.main.async { completed(.failure(MobileAttachmentError.unsupported)) }
            return UIViewController()
        }
        let controller = UIImagePickerController()
        controller.sourceType = .camera
        controller.allowsEditing = false
        controller.mediaTypes = [UTType.image.identifier]
        controller.delegate = context.coordinator
        return controller
    }
    func updateUIViewController(_ controller: UIViewController, context: Context) {}
    @MainActor
    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let owner: MobileCameraCapture
        init(owner: MobileCameraCapture) { self.owner = owner }
        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) { owner.cancelled() }
        func imagePickerController(_ picker: UIImagePickerController, didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            guard let image = info[.originalImage] as? UIImage, let data = image.jpegData(compressionQuality: 0.8) else {
                owner.completed(.failure(MobileAttachmentError.unreadable)); return
            }
            do { owner.completed(.success(try MobileAttachment(name: "Captured photo.jpg", data: data, isImage: true))) }
            catch { owner.completed(.failure(error)) }
        }
    }
}
