import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers
import Vision

/// On-device OCR of a single owner-selected image. The image is never sent to the Core.
public enum IngredientPhoto {
    public enum Failure: Error { case unreadable, tooLarge, noText, tooMuchText, missingPage, languageUnsupported }
    public static let maxBytes = 10 * 1024 * 1024
    private static let maxPixels = 25_000_000
    private static let maxThumbnail = 3_000

    public struct Line: Sendable {
        public let text: String
        public let confidence: Float
        public let region: CGRect
    }

    public struct Scan: Sendable {
        public let text: String
        public let lines: [Line]
        public var reviewLineNumbers: [Int] {
            lines.enumerated().compactMap { $0.element.confidence < 0.5 ? $0.offset + 1 : nil }
        }
    }

    public static func read(_ url: URL) throws -> String { try scan(url).text }

    public static func scan(_ url: URL) throws -> Scan { try scan(url, characterLimit: 2_000) }

    /// Immutable rendered bitmap and the text regions from that exact bitmap. Never persisted.
    public struct PagePreview: @unchecked Sendable {
        public let image: CGImage
        public let scan: Scan
        public let preparedWhileIndexing: Bool
        public let checkedTranscript: Bool
    }

    public struct SuggestedPageBatch: Sendable {
        public struct Page: Identifiable, Sendable {
            public let id: Int
            public let preview: PagePreview
        }

        public let pages: [Page]
        public let unavailable: [Int]
    }

    /// Keep a private batch small and in the order of the scanner's page report.
    public static func suggestedPDFPages(_ values: [Int]) -> [Int] {
        var seen = Set<Int>(), selected: [Int] = []
        for number in values where (1...9999).contains(number) && seen.insert(number).inserted {
            selected.append(number)
            if selected.count == 3 { break }
        }
        return selected
    }

    /// One stable, bounded owner selection, reusable for a second page without reopening any path.
    public struct ScanSnapshot: Sendable {
        public let name: String
        public let isPDF: Bool
        private let bytes: Data

        public init(_ url: URL) throws {
            bytes = try IngredientPhoto.selectedBytes(url)
            name = url.lastPathComponent
            isPDF = url.pathExtension.lowercased() == "pdf"
        }

        public func read(page: Int, language: String?) throws -> PagePreview {
            try Task.checkCancellation()
            if isPDF { return try IngredientPhoto.previewAttachmentPDF(bytes, pageNumber: page, language: language) }
            return try IngredientPhoto.previewAttachmentImage(bytes, language: language)
        }

        /// Recognize only the selected recommended pages from the same immutable bytes; preserve partial outcomes.
        public func readSuggestedPages(_ suggested: [Int], language: String?) throws -> SuggestedPageBatch {
            let selected = IngredientPhoto.suggestedPDFPages(suggested)
            guard isPDF, !selected.isEmpty else { throw Failure.missingPage }
            let quota = 48 * 1024 * 1024
            var available = quota, pages: [SuggestedPageBatch.Page] = [], unavailable: [Int] = []
            for number in selected {
                try Task.checkCancellation()
                do {
                    let preview = try read(page: number, language: language)
                    let row = preview.image.bytesPerRow
                    guard row > 0, preview.image.height <= available / row else {
                        unavailable.append(number)
                        continue
                    }
                    available -= row * preview.image.height
                    pages.append(.init(id: number, preview: preview))
                } catch is CancellationError {
                    throw CancellationError()
                } catch {
                    unavailable.append(number)
                }
            }
            return SuggestedPageBatch(pages: pages, unavailable: unavailable)
        }

    }

    public static func previewPage(_ url: URL, language: String? = nil) throws -> PagePreview {
        try previewAttachmentImage(selectedBytes(url), language: language)
    }

    /// For an explicitly reviewed image attachment. No filename or temporary copy is needed.
    public static func previewAttachmentImage(_ data: Data, language: String? = nil) throws -> PagePreview {
        guard !data.isEmpty, data.count <= maxBytes else { throw Failure.tooLarge }
        return try preview(thumbnail(data), language: language)
    }

    public struct VisualTopic: Identifiable, Equatable, Sendable {
        public let id: String
        public let confidence: Float
    }

    /// The caller explicitly selects one file. Only a bounded image is passed to the system classifier.
    public static func visualTopics(_ url: URL) throws -> [VisualTopic] {
        let image = try thumbnail(selectedBytes(url))
        return try visualTopics(image)
    }

    /// Also accepts the one bounded bitmap from a deliberately selected Photos search result.
    public static func visualTopics(_ image: CGImage) throws -> [VisualTopic] {
        try Task.checkCancellation()
        guard image.width > 0, image.height > 0, image.width <= maxPixels / image.height else { throw Failure.tooLarge }
        let request = VNClassifyImageRequest()
        try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
        try Task.checkCancellation()
        return visualTopics((request.results ?? []).map { ($0.identifier, $0.confidence) })
    }

    static func visualTopics(_ candidates: [(String, Float)]) -> [VisualTopic] {
        var seen = Set<String>()
        let ranked = candidates.filter { (0.35...1).contains($0.1) }.sorted { $0.1 > $1.1 }
        var result: [VisualTopic] = []
        for (raw, confidence) in ranked {
            let label = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard (1...80).contains(label.unicodeScalars.count),
                  !label.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
                  seen.insert(label.lowercased()).inserted else { continue }
            result.append(VisualTopic(id: label, confidence: confidence))
            if result.count == 5 { break }
        }
        return result
    }

    /// Rasterize just the explicitly selected PDF page into a fixed-size local bitmap.
    public static func previewPDFPage(_ url: URL, pageNumber: Int, language: String? = nil) throws -> PagePreview {
        try previewAttachmentPDF(selectedBytes(url), pageNumber: pageNumber, language: language)
    }

    /// The caller has reviewed one exact PDF attachment and chosen a single page for OCR.
    public static func previewAttachmentPDF(_ data: Data, pageNumber: Int, language: String? = nil) throws -> PagePreview {
        try Task.checkCancellation()
        guard !data.isEmpty, data.count <= maxBytes else { throw Failure.tooLarge }
        guard let provider = CGDataProvider(data: data as CFData),
              let document = CGPDFDocument(provider), !document.isEncrypted else { throw Failure.unreadable }
        guard pageNumber > 0, pageNumber <= document.numberOfPages,
              let page = document.page(at: pageNumber) else { throw Failure.missingPage }
        return try preview(pdfBitmap(page), language: language)
    }

    public static func previewPreparedPDF(_ input: IndexedPDFScanInput, page: Int) throws -> PagePreview {
        try Task.checkCancellation()
        guard !input.draft.isEmpty, let provider = CGDataProvider(data: input.data as CFData),
              let document = CGPDFDocument(provider), !document.isEncrypted, let selected = document.page(at: page) else { throw Failure.unreadable }
        let lines = input.draft.map {
            Line(text: $0.text, confidence: $0.confidence,
                 region: CGRect(x: $0.region[0], y: $0.region[1], width: $0.region[2], height: $0.region[3]))
        }
        let image = try pdfBitmap(selected)
        try Task.checkCancellation()
        return PagePreview(image: image, scan: Scan(text: lines.map(\.text).joined(separator: "\n"), lines: lines), preparedWhileIndexing: true, checkedTranscript: input.reviewed)
    }

    private static func preview(_ image: CGImage, language: String?) throws -> PagePreview {
        PagePreview(image: image, scan: try recognize(image, characterLimit: 12_000, language: language), preparedWhileIndexing: false, checkedTranscript: false)
    }

    /// Vision's origin is at the lower left. Convert to the displayed page's upper-left origin.
    public static func displayRegion(_ rect: CGRect, in size: CGSize) -> CGRect? {
        guard [rect.minX, rect.minY, rect.maxX, rect.maxY, size.width, size.height].allSatisfy(\.isFinite),
              size.width > 0, size.height > 0 else { return nil }
        let bounded = rect.intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        guard !bounded.isNull, !bounded.isEmpty else { return nil }
        return CGRect(x: bounded.minX * size.width, y: (1 - bounded.maxY) * size.height,
                      width: bounded.width * size.width, height: bounded.height * size.height)
    }

    private static func scan(_ url: URL, characterLimit: Int) throws -> Scan {
        return try recognize(thumbnail(selectedBytes(url)), characterLimit: characterLimit)
    }

    private static func selectedBytes(_ url: URL) throws -> Data {
        try Task.checkCancellation()
        do { return try SelectedFileSnapshot.read(url, maxBytes: maxBytes) }
        catch is SelectedFileSnapshot.TooLarge { throw Failure.tooLarge }
        catch { throw Failure.unreadable }
    }

    private static func pdfBitmap(_ page: CGPDFPage) throws -> CGImage {
        let crop = page.getBoxRect(.cropBox)
        guard crop.width.isFinite, crop.height.isFinite, crop.width > 0, crop.height > 0 else { throw Failure.unreadable }
        let swapped = page.rotationAngle % 180 != 0
        let ratio = min(crop.width, crop.height) / max(crop.width, crop.height)
        let short = max(1, Int((CGFloat(maxThumbnail) * ratio).rounded(.up)))
        let landscape = swapped ? crop.height > crop.width : crop.width > crop.height
        let width = landscape ? maxThumbnail : short
        let height = landscape ? short : maxThumbnail
        guard let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                                      space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
        else { throw Failure.unreadable }
        let target = CGRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height))
        context.setFillColor(red: 1, green: 1, blue: 1, alpha: 1)
        context.fill(target)
        context.concatenate(page.getDrawingTransform(.cropBox, rect: target, rotate: 0, preserveAspectRatio: true))
        try Task.checkCancellation()
        context.drawPDFPage(page)
        try Task.checkCancellation()
        guard let image = context.makeImage() else { throw Failure.unreadable }
        return image
    }

    /// The caller can pin a language for a frozen OCR fixture. Normal app reads use Vision's local detection.
    public static func scanFixture(_ bytes: Data, language: String) throws -> Scan {
        guard !bytes.isEmpty, bytes.count <= maxBytes else { throw Failure.tooLarge }
        return try recognize(thumbnail(bytes), characterLimit: 2_000, language: language)
    }

    public static func availableRecognitionLanguages() -> [String] {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        return Array(Set((try? request.supportedRecognitionLanguages()) ?? [])).sorted()
    }

    private static func recognize(_ image: CGImage, characterLimit: Int, language: String? = nil) throws -> Scan {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        if let language {
            let available = (try? request.supportedRecognitionLanguages()) ?? []
            guard let selected = available.first(where: { $0.caseInsensitiveCompare(language) == .orderedSame })
            else { throw Failure.languageUnsupported }
            request.recognitionLanguages = [selected]
        } else {
            request.automaticallyDetectsLanguage = true
        }
        try Task.checkCancellation()
        try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
        try Task.checkCancellation()
        let lines: [Line] = (request.results ?? []).compactMap { observation in
            guard let candidate = observation.topCandidates(1).first, !candidate.string.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            else { return nil }
            return Line(text: candidate.string, confidence: candidate.confidence, region: observation.boundingBox)
        }
        return try Scan(text: transcript(lines.map(\.text), characterLimit: characterLimit), lines: lines)
    }

    private static func thumbnail(_ data: Data) throws -> CGImage {
        let uncached = [kCGImageSourceShouldCache as String: false] as CFDictionary
        guard let source = CGImageSourceCreateWithData(data as CFData, uncached),
              CGImageSourceGetCount(source) == 1, let type = CGImageSourceGetType(source),
              [UTType.jpeg.identifier, UTType.png.identifier, UTType.heic.identifier].contains(type as String),
              let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, uncached) as? [String: Any],
              let width = properties[kCGImagePropertyPixelWidth as String] as? Int,
              let height = properties[kCGImagePropertyPixelHeight as String] as? Int,
              width > 0, height > 0 else { throw Failure.unreadable }
        guard width <= maxPixels / height else { throw Failure.tooLarge }
        let options: [String: Any] = [
            kCGImageSourceShouldCache as String: false, kCGImageSourceCreateThumbnailFromImageAlways as String: true,
            kCGImageSourceCreateThumbnailWithTransform as String: true, kCGImageSourceThumbnailMaxPixelSize as String: maxThumbnail,
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else { throw Failure.unreadable }
        return image
    }

    static func transcript(_ lines: [String], characterLimit: Int = 2_000) throws -> String {
        let text = lines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { throw Failure.noText }
        guard text.unicodeScalars.count <= characterLimit else { throw Failure.tooMuchText }
        return text
    }
}
