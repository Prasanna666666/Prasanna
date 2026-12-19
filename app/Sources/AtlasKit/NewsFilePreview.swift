import Foundation

public struct NewsFilePreview: Decodable, Equatable, Sendable {
    public struct Headline: Decodable, Equatable, Sendable, Identifiable {
        public let id: String
        public let title: String
        public let published: String
        public let reportedDateKind: DateKind?
        public let sourceUrl: URL
        public let publisherCategory: PublisherCategory?
        public let publisherExcerpt: String?
        public let reportedUpdatedAt: String?

        public enum PublisherCategory: String, Decodable, Equatable, Sendable {
            case announcement, analysis, rumour

            public var label: String {
                switch self {
                case .announcement: return "Publisher calls this an announcement"
                case .analysis: return "Publisher calls this analysis"
                case .rumour: return "Publisher calls this a rumour"
                }
            }
        }

        public enum DateKind: String, Decodable, Equatable, Sendable {
            case published, updated
        }

        public var displayedUTCStamp: String? {
            let clock = ISO8601DateFormatter()
            guard let time = clock.date(from: published) else { return nil }
            return clock.string(from: time)
        }

        public var dateLabel: String {
            let stamp = String(published.prefix(10))
            switch reportedDateKind {
            case .published: return "Reported publication: " + stamp
            case .updated: return "Reported update: " + stamp + " · publication date not supplied"
            case nil: return "Feed date: " + stamp
            }
        }
    }

    public let entryCount: Int
    public let accepted: Int
    public let headlines: [Headline]

    public static func decode(_ raw: [String: Any]) throws -> Self {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let result = try decoder.decode(Self.self, from: JSONSerialization.data(withJSONObject: raw))
        guard (0...12_000).contains(result.entryCount), (0...result.entryCount).contains(result.accepted), result.headlines.count == min(25, result.accepted),
              Set(result.headlines.map(\.id)).count == result.headlines.count,
              result.headlines.allSatisfy({ $0.sourceUrl.scheme == "https" && $0.sourceUrl.user == nil && $0.sourceUrl.password == nil })
        else { throw AtlasError.core(code: "internal_error") }
        return result
    }
}

public enum LocalHeadlineDesk {
    public static let maxFeeds = 4

    public struct PriorityHeadline: Equatable {
        public let headline: NewsFilePreview.Headline
        public let matchedTopics: [String]
        /// One-based positions in the currently selected files, not a count of independent sources.
        public let fileNumbers: [Int]
    }

    public static let maxTopicLength = 40
    public static let maxTopicInput = 300
    public static let maxTopics = 8

    /// A valid draft is interpreted whole. Oversized or invalid drafts are never partly applied or saved.
    public static func topicTerms(_ raw: String) -> [String]? {
        guard raw.count <= maxTopicInput,
              !raw.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else { return nil }
        var seen = Set<String>(), terms: [String] = []
        for part in raw.split(separator: ",") {
            let topic = part.trimmingCharacters(in: .whitespacesAndNewlines)
            if topic.isEmpty { continue }
            guard (2...maxTopicLength).contains(topic.count) else { return nil }
            let key = topic.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "en_US_POSIX"))
            if seen.insert(key).inserted { terms.append(topic) }
            guard terms.count <= maxTopics else { return nil }
        }
        return terms
    }

    /// Literal topic matches only. Repeated terms do not add weight; equal ranks retain the original date order.
    public static func prioritised(from feeds: [NewsFilePreview], matching search: String, topics raw: String) -> [PriorityHeadline] {
        guard let topics = topicTerms(raw) else { return [] }
        var filesByArticle: [String: Set<Int>] = [:]
        for (index, feed) in feeds.prefix(maxFeeds).enumerated() {
            for headline in feed.headlines {
                filesByArticle[articleKey(headline), default: []].insert(index + 1)
            }
        }
        return headlines(from: feeds, matching: search).enumerated().map { index, headline in
            (index, PriorityHeadline(
                headline: headline,
                matchedTopics: topics.filter { headline.title.localizedStandardContains($0) },
                fileNumbers: (filesByArticle[articleKey(headline)] ?? []).sorted()
            ))
        }.sorted { lhs, rhs in
            let a = lhs.1.matchedTopics.count, b = rhs.1.matchedTopics.count
            return a == b ? lhs.0 < rhs.0 : a > b
        }.map { $0.1 }
    }

    /// Preview only: preserve the entire query string (it can identify the article). A fragment does not identify a different article.
    public static func headlines(from feeds: [NewsFilePreview], matching search: String = "") -> [NewsFilePreview.Headline] {
        let term = search.trimmingCharacters(in: .whitespacesAndNewlines)
        let rows = feeds.prefix(maxFeeds).flatMap(\.headlines).sorted {
            if $0.published != $1.published { return $0.published > $1.published }
            if $0.sourceUrl.absoluteString != $1.sourceUrl.absoluteString { return $0.sourceUrl.absoluteString < $1.sourceUrl.absoluteString }
            return $0.id < $1.id
        }
        var seen = Set<String>()
        return rows.filter { row in
            guard seen.insert(articleKey(row)).inserted else { return false }
            return term.isEmpty || row.title.localizedStandardContains(term)
        }
    }

    public struct DailyGroup: Identifiable {
        public let id: String
        public let heading: PriorityHeadline
        public let linked: [PriorityHeadline]
    }

    /// Group identical normalized headlines on the same reported UTC date.
    /// Same wording is not independent support or proof that the stories are identical.
    public static func dailyGroups(_ items: [PriorityHeadline], muted: String, now: Date) -> [DailyGroup] {
        guard let forbidden = topicTerms(muted) else { return [] }
        let clock = ISO8601DateFormatter()
        var order: [String] = []
        var groups: [String: [PriorityHeadline]] = [:]
        for item in items {
            let story = item.headline
            guard !forbidden.contains(where: { story.title.localizedStandardContains($0) }),
                  let date = clock.date(from: story.reportedUpdatedAt ?? story.published),
                  (0...86_400).contains(now.timeIntervalSince(date)) else { continue }
            let words = story.title.folding(options: [.caseInsensitive, .diacriticInsensitive],
                                            locale: Locale(identifier: "en_US_POSIX"))
                .split(whereSeparator: { !$0.isLetter && !$0.isNumber }).joined(separator: " ")
            let key = String((story.reportedUpdatedAt ?? story.published).prefix(10)) + "|" + words
            if groups[key] == nil { order.append(key) }
            groups[key, default: []].append(item)
        }
        return order.prefix(12).compactMap { key in
            guard let versions = groups[key], let first = versions.first else { return nil }
            return DailyGroup(id: key, heading: first, linked: Array(versions.dropFirst()))
        }
    }

    public struct TopicSection: Identifiable {
        public let id: String
        public let groups: [DailyGroup]
    }

    public static func byTopic(_ groups: [DailyGroup]) -> [TopicSection] {
        var order: [String] = []
        var sections: [String: [DailyGroup]] = [:]
        for group in groups {
            let topic = group.heading.matchedTopics.first ?? "Other selected headlines"
            if sections[topic] == nil { order.append(topic) }
            sections[topic, default: []].append(group)
        }
        return order.map { TopicSection(id: $0, groups: sections[$0] ?? []) }
    }

    private static func articleKey(_ row: NewsFilePreview.Headline) -> String {
        var parts = URLComponents(url: row.sourceUrl, resolvingAgainstBaseURL: false)
        parts?.fragment = nil
        return parts?.url?.absoluteString ?? row.sourceUrl.absoluteString
    }
}
