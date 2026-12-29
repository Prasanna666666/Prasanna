import CoreGraphics
import Foundation
import ImageIO
import Vision

/// CHAT-03: what one picture shows, found on this device by Apple's recognition, as plain text for a question. The picture is not sent, saved or indexed.
/// No kind of picture is singled out: everything the recognition offers is reported and the model works with it.
public enum PhotoLook {
    static let maximumText = 3_900  // the Core takes 4,000 characters
    static let minimumConfidence: Float = 0.3

    struct Line { let text: String; let box: CGRect }

    /// The description, or nil when nothing could be recognised.
    public static func describe(_ data: Data) async -> String? {
        await Task.detached(priority: .userInitiated) { look(data) }.value
    }

    static func look(_ data: Data) -> String? {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceThumbnailMaxPixelSize: 4_096,
                kCGImageSourceCreateThumbnailWithTransform: true
              ] as CFDictionary) else { return nil }
        let words = VNRecognizeTextRequest()
        words.recognitionLevel = .accurate
        words.automaticallyDetectsLanguage = true
        words.minimumTextHeight = 0.004  // small print on a label or a shelf
        let things = VNClassifyImageRequest(), animals = VNRecognizeAnimalsRequest(), codes = VNDetectBarcodesRequest()
        let faces = VNDetectFaceRectanglesRequest(), people = VNDetectHumanRectanglesRequest()
        let handler = VNImageRequestHandler(cgImage: image, options: [:])
        for request in [words, things, animals, codes, faces, people] as [VNRequest] {
            try? handler.perform([request])  // one kind this device cannot run must not hide the others
        }
        var parts: [String] = []
        let kinds = (animals.results ?? []).compactMap { $0.labels.first?.identifier.lowercased() }
            + (things.results ?? []).filter { $0.confidence >= minimumConfidence }.sorted { $0.confidence > $1.confidence }
                .prefix(24).map { $0.identifier.replacingOccurrences(of: "_", with: " ") }
        if !kinds.isEmpty { parts.append("Shows: " + unique(kinds).joined(separator: ", ") + ".") }
        let count = max(faces.results?.count ?? 0, people.results?.count ?? 0)
        if count > 0 { parts.append(count == 1 ? "1 person is in it." : "\(count) people are in it.") }
        let payloads = unique((codes.results ?? []).compactMap(\.payloadStringValue))
        if !payloads.isEmpty { parts.append("Codes: " + payloads.prefix(8).joined(separator: "; ") + ".") }
        let read = (words.results ?? []).compactMap { found in
            found.topCandidates(1).first.map { Line(text: $0.string, box: found.boundingBox) }
        }
        let groups = grouped(read)
        if !groups.isEmpty {
            parts.append("Written in it, by where it stands in the picture (small or hidden words can be missing or misread):")
            parts += groups.map { "- \(place($0)): " + $0.map(\.text).joined(separator: " | ") }
        }
        return parts.isEmpty ? nil : String(parts.joined(separator: "\n").prefix(maximumText))
    }

    /// Words that stand together, such as those on one label, stay together. Read top to bottom, then left to right.
    static func grouped(_ lines: [Line]) -> [[Line]] {
        var groups: [[Line]] = []
        for line in lines.sorted(by: { $0.box.maxY > $1.box.maxY }) {
            let near = line.box.insetBy(dx: -line.box.height, dy: -line.box.height * 1.2)
            let touching = groups.indices.filter { index in groups[index].contains { near.intersects($0.box) } }
            guard let first = touching.first else { groups.append([line]); continue }
            for index in touching.dropFirst().reversed() { groups[first] += groups.remove(at: index) }
            groups[first].append(line)
        }
        return groups
    }

    private static func place(_ group: [Line]) -> String {
        let box = group.dropFirst().reduce(group[0].box) { $0.union($1.box) }
        let across = box.midX < 1 / 3 ? "left" : box.midX > 2 / 3 ? "right" : "middle"
        let down = box.midY > 2 / 3 ? "top" : box.midY < 1 / 3 ? "bottom" : "centre"  // Vision counts from the bottom
        return "\(down) \(across)"
    }

    private static func unique(_ values: [String]) -> [String] {
        var seen: Set<String> = []
        return values.filter { seen.insert($0).inserted }
    }
}
