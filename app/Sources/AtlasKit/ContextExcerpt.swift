import Foundation

/// A temporary, extractive view of owner-supplied text. Nothing from this helper goes to Ask, a model or a connector.
public enum ContextExcerpt {
    public static let byteLimit = 12_000

    public struct Highlight: Equatable, Identifiable {
        public let line: Int
        public let text: String
        public let shortened: Bool
        public var id: Int { line }
    }

    public static func isRequest(_ text: String) -> Bool {
        let prompt = text.lowercased().trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: "?.!")))
        return ["summarise what i am looking at", "summarize what i am looking at",
                "summarise what i'm looking at", "summarize what i'm looking at",
                "summarise what i’m looking at", "summarize what i’m looking at"].contains(prompt)
    }

    public static func reviewQuestion(_ input: String) -> String? {
        let question = input.trimmingCharacters(in: .whitespacesAndNewlines)
        let scalars = question.unicodeScalars
        guard (1...400).contains(scalars.count), scalars.allSatisfy({ scalar in
            if scalar.value == 32 { return true }
            switch scalar.properties.generalCategory {
            case .control, .format, .surrogate, .privateUse, .unassigned,
                 .lineSeparator, .paragraphSeparator, .spaceSeparator: return false
            default: return true
            }
        }) else { return nil }
        return question
    }

    public static func acceptSelection(_ items: [String]) -> String? {
        guard items.count == 1, let text = items.first, text.utf8.count <= byteLimit,
              !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !text.unicodeScalars.contains(where: { $0.value == 0 }) else { return nil }
        return text
    }

    /// Local line number within the displayed excerpt, not a document page, only if the literal evidence occurs once.
    public static func uniqueQuoteLine(_ quote: String, in reviewed: String) -> Int? {
        guard acceptSelection([reviewed]) != nil, !quote.isEmpty,
              let first = reviewed.range(of: quote, options: .literal) else { return nil }
        // Search after the first character, not after the matched range: overlapping occurrences are ambiguous too.
        let next = reviewed.index(after: first.lowerBound)
        guard reviewed.range(of: quote, options: .literal, range: next..<reviewed.endIndex) == nil else { return nil }
        let prefix = reviewed[..<first.lowerBound].replacingOccurrences(of: "\r\n", with: "\n")
        return 1 + prefix.reduce(0) { count, char in count + (char == "\r" || char == "\n" ? 1 : 0) }
    }

    /// One explicitly entered literal phrase; no query expansion and no inference.
    public static func literalMatches(_ search: String, in reviewed: String) -> [Highlight] {
        guard acceptSelection([reviewed]) != nil, let phrase = reviewQuestion(search) else { return [] }
        let lines = reviewed.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
        return Array(lines.components(separatedBy: "\n").enumerated().lazy.compactMap { offset, line -> Highlight? in
            guard line.range(of: phrase, options: [.literal, .caseInsensitive], locale: Locale(identifier: "en_US_POSIX")) != nil else { return nil }
            return Highlight(line: offset + 1, text: line, shortened: false)
        }.prefix(6))
    }

    private static let keyPointPrefixes = [
        "summary:", "decision:", "conclusion:", "result:", "deadline:", "next step:", "action required:",
        "samenvatting:", "besluit:", "vervolgstap:", "résumé :", "décision :", "conclusion :"
    ]

    private static func isKeyPoint(_ line: String) -> Bool {
        let folded = line.lowercased()
        return keyPointPrefixes.contains(where: { folded.hasPrefix($0) })
    }

    public static func highlights(_ reviewed: String) -> [Highlight] {
        guard acceptSelection([reviewed]) != nil else { return [] }
        let lines = reviewed.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
        var seen = Set<String>()
        let candidates = lines.components(separatedBy: "\n").enumerated().compactMap { offset, raw -> Highlight? in
            let line = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !line.isEmpty, seen.insert(line).inserted else { return nil }
            let excerpt = String(line.prefix(320))
            return Highlight(line: offset + 1, text: excerpt, shortened: excerpt != line)
        }
        guard candidates.count > 4 else { return candidates }
        let last = candidates.count - 1
        let keys = candidates.filter { isKeyPoint($0.text) }
        var chosen: [Highlight] = []
        for candidate in Array(keys.prefix(4)) + [0, last / 3, last * 2 / 3, last].map({ candidates[$0] }) {
            if !chosen.contains(where: { $0.line == candidate.line }) { chosen.append(candidate) }
            if chosen.count == 4 { break }
        }
        return chosen.sorted { $0.line < $1.line }
    }
}
