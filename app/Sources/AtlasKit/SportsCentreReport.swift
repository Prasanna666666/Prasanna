import Foundation

public struct SportsCentreReport: Decodable, Sendable {
    public enum Status: String, Decodable, Sendable {
        case reported, unavailable
        case unsupportedQuestion = "unsupported_question"
        case chooseSeason = "choose_season"
        case notConnected = "not_connected"
    }
    public struct Source: Decodable, Sendable {
        public let publisher: String
        public let sourceURL: String
        public let updatedAt: String
        public let snapshotSHA256: String?
        enum CodingKeys: String, CodingKey {
            case publisher, sourceURL = "source_url", updatedAt = "updated_at"
            case snapshotSHA256 = "snapshot_sha256"
        }
        public var publicLink: URL? {
            guard let url = URLComponents(string: sourceURL), url.scheme == "https", url.host != nil,
                  url.user == nil, url.password == nil, url.path.count <= 220, url.query == nil, url.fragment == nil else { return nil }
            return url.url
        }
    }

    public struct Row: Decodable, Identifiable, Sendable {
        public let id: String
        public let kind: String
        public let competition: String
        public let season: String
        public let home: String?
        public let away: String?
        public let state: String?
        public let startsAt: String?
        public let observedAt: String?
        public let scoreContext: String?
        public let homeScore: Int?
        public let awayScore: Int?
        public let team: String?
        public let rank: Int?
        public let played: Int?
        public let points: Int?
        public let subject: String?
        public let subjectKind: String?
        public let metric: String?
        public let value: Int?
        enum CodingKeys: String, CodingKey {
            case id, kind, competition, season, home, away, state, team, rank, played, points, subject, metric, value
            case startsAt = "starts_at", observedAt = "observed_at", homeScore = "home_score", awayScore = "away_score", subjectKind = "subject_kind", scoreContext = "score_context"
        }
    }

    public struct Comparison: Decodable, Sendable {
        public let firstTeam: String
        public let secondTeam: String
        public let recordedMatches: Int
        public let firstWins: Int
        public let secondWins: Int
        public let draws: Int
        public let ties: Int
        public let noResult: Int
        public let unknown: Int
        enum CodingKeys: String, CodingKey {
            case firstTeam = "first_team", secondTeam = "second_team", recordedMatches = "recorded_matches"
            case firstWins = "first_wins", secondWins = "second_wins", draws, ties, noResult = "no_result", unknown = "outcome_unknown"
        }
    }

    public let status: Status
    public let source: Source?
    public let coverage: String?
    public let rows: [Row]?
    public let truncated: Bool?
    public let comparison: Comparison?
}
