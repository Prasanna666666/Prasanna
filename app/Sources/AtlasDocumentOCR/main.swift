import AtlasKit
import CoreGraphics
import CoreText
import CryptoKit
import Darwin
import Foundation

/// Private pipe-only runner. The caller supplies one bounded PDF and one page, never a path.
private let maximumInput = 2_000_000

private struct OCRReply: Encodable {
    struct Line: Encodable {
        let text: String
        let confidence: Float
        let region: [Double]
    }

    let sha256: String
    let page: Int
    let lines: [Line]
}

private enum InvalidInput: Error { case shape, limit }

private func boundedPDF() throws -> Data {
    var payload = Data()
    while let chunk = try FileHandle.standardInput.read(upToCount: min(64_000, maximumInput + 1 - payload.count)), !chunk.isEmpty {
        payload.append(chunk)
        guard payload.count <= maximumInput else { throw InvalidInput.limit }
    }
    guard !payload.isEmpty else { throw InvalidInput.shape }
    return payload
}

private func readOnePage() throws -> OCRReply {
    guard CommandLine.arguments.count == 2, let page = Int(CommandLine.arguments[1]), (1...2_000).contains(page),
          String(page) == CommandLine.arguments[1] else { throw InvalidInput.shape }
    let bytes = try boundedPDF()
    let scan = try IngredientPhoto.previewAttachmentPDF(bytes, pageNumber: page).scan
    guard !scan.lines.isEmpty, scan.lines.count <= 256, scan.lines.allSatisfy({
        (1...1_200).contains($0.text.unicodeScalars.count) && $0.confidence.isFinite && (0...1).contains($0.confidence)
    }) else { throw InvalidInput.limit }
    let hash = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
    return OCRReply(sha256: hash, page: page, lines: scan.lines.map {
        let box = $0.region
        return .init(text: $0.text, confidence: $0.confidence,
                     region: [Double(box.minX), Double(box.minY), Double(box.width), Double(box.height)])
    })
}

/// A fixed raster-only test page. This mode takes no user input, path, text or destination.
private func fixedQualificationPDF() throws -> Data {
    let width = 640, height = 180, colour = CGColorSpaceCreateDeviceRGB()
    let bounds = CGRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height))
    guard let canvas = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                 bytesPerRow: width * 4, space: colour, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { throw InvalidInput.shape }
    canvas.setFillColor(CGColor(gray: 1, alpha: 1))
    canvas.fill(bounds)
    let fixture = NSAttributedString(string: "ATLAS OCR 4729", attributes: [
        NSAttributedString.Key(kCTFontAttributeName as String): CTFontCreateWithName("Helvetica" as CFString, 44, nil),
        NSAttributedString.Key(kCTForegroundColorAttributeName as String): CGColor(gray: 0, alpha: 1),
    ])
    canvas.textPosition = CGPoint(x: 55, y: 68)
    CTLineDraw(CTLineCreateWithAttributedString(fixture), canvas)
    let data = NSMutableData()
    var media = bounds
    guard let image = canvas.makeImage(), let consumer = CGDataConsumer(data: data as CFMutableData),
          let pdf = CGContext(consumer: consumer, mediaBox: &media, nil) else { throw InvalidInput.shape }
    pdf.beginPDFPage(nil)
    pdf.draw(image, in: bounds)
    pdf.endPDFPage()
    pdf.closePDF()
    guard (1...maximumInput).contains(data.length) else { throw InvalidInput.limit }
    return data as Data
}

do {
    let output: Data
    if CommandLine.arguments.count == 2 && CommandLine.arguments[1] == "--qualification-ready" {
        output = Data("atlas-native-ocr-ready\n".utf8)
    } else if CommandLine.arguments.count == 2 && CommandLine.arguments[1] == "--fixed-qualification-pdf" {
        output = try fixedQualificationPDF()
    } else {
        output = try JSONEncoder().encode(readOnePage())
        guard output.count <= 100_000 else { throw InvalidInput.limit }
    }
    try FileHandle.standardOutput.write(contentsOf: output)
} catch {
    // Never echo a failure containing source bytes, a filename, or OCR text.
    FileHandle.standardError.write(Data("Local document OCR was unavailable.\n".utf8))
    exit(1)
}
