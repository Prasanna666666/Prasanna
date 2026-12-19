import Foundation

public struct HistoricCricketResult: Equatable, Sendable {
    public struct Match: Equatable, Sendable {
        public let winner: String
        public let opponent: String
        public let completed: String
        public let venue: String
        public let margin: String
        public let source: URL

        public var summary: String {
            let names = ["NZ": "New Zealand", "AUS": "Australia", "IND": "India", "ENG": "England"]
            return "\(names[winner] ?? winner) beat \(names[opponent] ?? opponent) by \(margin) at \(venue) on \(completed)."
        }
    }

    public let coveredFrom: String
    public let coveredThrough: String
    public let coverageSource: URL
    public let stale: Bool
    public let match: Match?
}

public enum CricketHistoryOutcome: Equatable, Sendable {
    case unavailable, unsupported, historical(HistoricCricketResult)

    private static func source(_ value: Any?) -> URL? {
        guard let text = value as? String, let url = URL(string: text), url.scheme == "https",
              let host = url.host, !host.isEmpty, url.user == nil, url.password == nil else { return nil }
        return url
    }

    public static func parse(_ response: [String: Any]) -> Self {
        if response["answer"] is NSNull { return .unsupported }
        guard let row = response["answer"] as? [String: Any], let from = row["covered_from"] as? String,
              let through = row["covered_through"] as? String, from <= through,
              let coverage = source(row["coverage_source"]), let stale = row["stale"] as? Bool else { return .unavailable }
        var match: HistoricCricketResult.Match?
        if !(row["match"] is NSNull) {
            guard let item = row["match"] as? [String: Any], let winner = item["winner"] as? String, let opponent = item["opponent"] as? String,
                  let completed = item["completed"] as? String, from <= completed, completed <= through,
                  let venue = item["venue"] as? String, let margin = item["margin"] as? String,
                  let matchSource = source(item["source"]) else { return .unavailable }
            match = .init(winner: winner, opponent: opponent, completed: completed, venue: venue, margin: margin, source: matchSource)
        }
        return .historical(.init(coveredFrom: from, coveredThrough: through, coverageSource: coverage, stale: stale, match: match))
    }
}
