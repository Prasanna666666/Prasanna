import Foundation

/// A retrieved public page, never a personal citation or an instruction.
public struct PublicResearch: Sendable {
    public let url: URL
    public let domain: String
    public let retrievedAt: Date
    public let reportedPublication: Date?
    public let text: String
    public let limited: Bool
    public let instructionLike: Bool

    public init?(_ payload: [String: Any]) {
        guard payload["trust"] as? String == "untrusted", payload["authority"] as? String == "none",
              let raw = payload["url"] as? String, let url = URL(string: raw),
              url.scheme?.lowercased() == "https", url.user == nil, url.password == nil, url.port == nil || url.port == 443,
              let domain = payload["domain"] as? String, !domain.isEmpty,
              url.host?.lowercased() == domain.lowercased(),
              let stamp = payload["retrieved_at"] as? String,
              let date = Self.parseDate(stamp),
              let text = payload["text"] as? String,
              let truncated = payload["truncated"] as? Bool,
              let flags = payload["injection_flags"] as? [String] else { return nil }
        self.url = url
        self.domain = domain
        retrievedAt = date
        reportedPublication = (payload["published_at"] as? String).flatMap(Self.parseDate).flatMap { $0 <= date ? $0 : nil }
        self.text = String(text.prefix(12_000))
        limited = truncated || self.text.count != text.count
        instructionLike = !flags.isEmpty
    }

    /// A fragment selects a section of the same page; it is not another research source.
    public func matchesPage(_ other: PublicResearch) -> Bool {
        func page(_ url: URL) -> String? {
            guard var components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
            components.scheme = components.scheme?.lowercased()
            components.host = components.host?.lowercased()
            if components.port == 443 { components.port = nil }
            if components.path.isEmpty { components.path = "/" }
            components.fragment = nil
            return components.string
        }
        guard let key = page(url) else { return url == other.url }
        return key == page(other.url)
    }

    private static func parseDate(_ text: String) -> Date? {
        let parser = ISO8601DateFormatter()
        parser.formatOptions.insert(.withFractionalSeconds)
        return parser.date(from: text) ?? ISO8601DateFormatter().date(from: text)
    }

    public static func query(_ draft: String) -> String? {
        let trimmed = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...256).contains(trimmed.unicodeScalars.count),
              !trimmed.unicodeScalars.contains(where: { $0.value < 32 }) else { return nil }
        return trimmed
    }
}

/// "Ready" means a provider is configured, not that the network can be reached.
public enum PublicResearchAvailability: Equatable, Sendable {
    case ready, off, notSetUp, unknown

    public init(_ payload: [String: Any]) {
        guard case .loaded(let rows) = Capabilities.from(payload),
              let row = rows.first(where: { $0.kind == "research" && $0.code == "public_web" }) else {
            self = .unknown
            return
        }
        switch row.state {
        case "on": self = .ready
        case "off": self = .off
        case "not_set_up": self = .notSetUp
        default: self = .unknown
        }
    }
}

/// Local timeboxing only: never submits the goal, writes it to storage, or represents public pages as verified.
public struct StudyOutline: Equatable, Sendable {
    public let goal: String
    public let frameMinutes: Int
    public let readMinutes: Int
    public let recallMinutes: Int

    public init?(goal: String, minutes: Int) {
        let cleaned = goal.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...160).contains(cleaned.count), [15, 30, 60].contains(minutes),
              !cleaned.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else { return nil }
        self.goal = cleaned
        frameMinutes = minutes / 5
        readMinutes = minutes * 3 / 5
        recallMinutes = minutes - frameMinutes - readMinutes
    }
}

/// A local study aid: exact excerpts from retrieved text, never a generated factual claim.
/// An instruction-like source is excluded from the brief, but remains visible for inspection.
public struct StudyBrief: Sendable {
    public struct Evidence: Sendable, Identifiable {
        public let url: URL
        public let domain: String
        public let excerpt: String
        public let retrievedAt: Date
        public let reportedPublication: Date?
        public let limited: Bool
        public var id: URL { url }
    }

    public let evidence: [Evidence]
    public let excludedCount: Int
    public let sameSite: Bool
    public let sameWording: Bool

    public init(goal: String, pages: [PublicResearch]) {
        let terms = Self.words(goal)
        var unique: [PublicResearch] = []
        var notes: [Evidence] = []
        for page in pages {
            guard !unique.contains(where: { $0.matchesPage(page) }) else { continue }
            unique.append(page)
            guard !page.instructionLike, !terms.isEmpty, let excerpt = Self.excerpt(in: page.text, terms: terms) else { continue }
            notes.append(Evidence(url: page.url, domain: page.domain, excerpt: excerpt,
                                  retrievedAt: page.retrievedAt, reportedPublication: page.reportedPublication,
                                  limited: page.limited))
        }
        evidence = notes
        excludedCount = pages.count - notes.count
        sameSite = notes.count > 1 && Set(notes.map { $0.domain.lowercased() }).count < notes.count
        let phrases = notes.map { $0.excerpt.lowercased().split(whereSeparator: \.isWhitespace).joined(separator: " ") }
        sameWording = Set(phrases).count < phrases.count
    }

    private static let ordinaryWords: Set<String> = ["and", "are", "can", "could", "does", "for", "from", "have",
                                                       "how", "that", "the", "this", "what", "when", "where", "with", "would"]
    private static func words(_ text: String) -> Set<String> {
        Set(text.lowercased().split(whereSeparator: { !$0.isLetter && !$0.isNumber })
            .map(String.init).filter { $0.count >= 3 && !ordinaryWords.contains($0) })
    }

    private static func excerpt(in text: String, terms: Set<String>) -> String? {
        // Keep the original wording. Rank each short line or complete sentence by lexical overlap.
        let marks: Set<Character> = [".", "!", "?", "。", "！", "？", "\n"]
        var start = text.startIndex
        var index = start
        var bestScore = 0
        var best: String?
        while index < text.endIndex {
            let next = text.index(after: index)
            if marks.contains(text[index]) || next == text.endIndex {
                let candidate = text[start..<next].trimmingCharacters(in: .whitespacesAndNewlines)
                if (20...420).contains(candidate.count) {
                    let score = words(candidate).intersection(terms).count
                    if score > bestScore {
                        best = candidate
                        bestScore = score
                    }
                }
                start = next
            }
            index = next
        }
        return best
    }
}
