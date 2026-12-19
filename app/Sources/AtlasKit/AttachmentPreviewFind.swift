import Foundation

/// Searches one already-delivered preview in memory. It never requests more data or indexes the text.
public enum AttachmentPreviewFind {
    public enum Result: Equatable, Sendable {
        case noQuery
        case queryTooLong
        case previewTooLong
        case matches([String], more: Bool)
    }

    public static let maxQueryScalars = 120
    public static let maxPreviewScalars = 100_000
    private static let maxLines = 20
    private static let context = 60

    public static func find(_ query: String, in text: String) -> Result {
        guard query.unicodeScalars.count <= maxQueryScalars else { return .queryTooLong }
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !needle.isEmpty else { return .noQuery }
        guard text.unicodeScalars.count <= maxPreviewScalars else { return .previewTooLong }
        var snippets: [String] = []
        var more = false
        text.enumerateLines { line, stop in
            guard let match = line.range(of: needle, options: [.caseInsensitive, .diacriticInsensitive]) else { return }
            if snippets.count == maxLines {
                more = true
                stop = true
                return
            }
            let start = line.index(match.lowerBound, offsetBy: -context, limitedBy: line.startIndex) ?? line.startIndex
            let end = line.index(match.upperBound, offsetBy: context, limitedBy: line.endIndex) ?? line.endIndex
            snippets.append((start == line.startIndex ? "" : "…") + String(line[start..<end]) + (end == line.endIndex ? "" : "…"))
        }
        return .matches(snippets, more: more)
    }

    public enum ScanResult: Equatable, Sendable {
        case noQuery
        case queryTooLong
        case previewTooLong
        case matches([Int], more: Bool)
    }

    /// The positions refer to the unchanged recognition lines, so confidence and page provenance are not shifted by filtering.
    public static func scanLineMatches(_ query: String, lines: [String]) -> ScanResult {
        guard query.unicodeScalars.count <= maxQueryScalars else { return .queryTooLong }
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !needle.isEmpty else { return .noQuery }
        guard lines.reduce(0, { $0 + $1.unicodeScalars.count }) <= maxPreviewScalars else { return .previewTooLong }
        var found: [Int] = []
        for (index, line) in lines.enumerated() {
            guard line.range(of: needle, options: [.caseInsensitive, .diacriticInsensitive]) != nil else { continue }
            if found.count == maxLines { return .matches(found, more: true) }
            found.append(index)
        }
        return .matches(found, more: false)
    }

}
