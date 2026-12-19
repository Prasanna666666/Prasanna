import Foundation

public struct CricketMatchResult: Identifiable, Equatable, Sendable {
    public let id: String
    public let date: String
    public let outcome: String
    public let venue: String?
    public let city: String?

    public init(id: String, date: String, outcome: String, venue: String? = nil, city: String? = nil) {
        self.id = id
        self.date = date
        self.outcome = outcome
        self.venue = venue
        self.city = city
    }
}

public struct CricketSeriesSummary: Equatable, Sendable {
    public let label: String
    public let team: String
    public let opponent: String
    public let matches: Int
    public let first: String
    public let last: String
    public let won: Int
    public let lost: Int
    public let drawn: Int
    public let tied: Int
    public let noResult: Int
    public let matchIDs: [String]
}

public struct CricketInningsHigh: Equatable, Sendable {
    public let runs: Int
    public let matches: Int
    public let matchIDs: [String]
}

public struct CricketBattingSummary: Equatable, Sendable {
    public let player: String
    public let runs: Int
    public let matches: Int
    public let battingMatches: Int
    public let appearances: Int
    public let first: String
    public let last: String
    public let matchIDs: [String]
    public var dismissals: Int? = nil
    public var average: String? = nil
    public var highest: CricketInningsHigh? = nil
    public var outcomeFilter: String? = nil
}

public struct CricketBowlingSummary: Equatable, Sendable {
    public let player: String
    public let wickets: Int
    public let matches: Int
    public let bowlingMatches: Int
    public let appearances: Int
    public let first: String
    public let last: String
    public let matchIDs: [String]
    public var outcomeFilter: String? = nil
}

public struct CricketLeaders: Decodable, Equatable, Sendable {
    public struct Row: Decodable, Identifiable, Equatable, Sendable {
        public let rank: Int
        public let player: String
        public let playerId: String
        public let total: Int
        public let appearances: Int
        public let matchIds: [String]
        public var id: String { playerId }
    }
    public let metric: String
    public let team: String
    public let opponent: String
    public let outcomeFilter: String?
    public let comparison: Bool?
    public let matches: Int
    public let covered: Int
    public let players: Int
    public let tiedCutoff: Bool
    public let firstDate: String
    public let lastDate: String
    public let rows: [Row]

    static func from(_ raw: [String: Any]) -> Self? {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        guard let data = try? JSONSerialization.data(withJSONObject: raw),
              let snapshot = try? decoder.decode(Self.self, from: data),
              snapshot.comparison == nil || (snapshot.comparison == true && snapshot.players == 2 && snapshot.rows.count == 2),
              ["runs", "wickets"].contains(snapshot.metric), (1...6_000).contains(snapshot.matches),
              (1...snapshot.matches).contains(snapshot.covered), (1...10).contains(snapshot.rows.count),
              snapshot.rows.count <= snapshot.players,
              Set(snapshot.rows.map(\.id)).count == snapshot.rows.count,
              snapshot.firstDate <= snapshot.lastDate else { return nil }
        var previous: Row?
        let bound = snapshot.metric == "runs" ? 6000 : 20
        for (index, row) in snapshot.rows.enumerated() {
            guard row.playerId.range(of: #"^[0-9a-f]{8}$"#, options: .regularExpression) != nil,
                  (1...80).contains(row.player.unicodeScalars.count), (1...snapshot.covered).contains(row.appearances),
                  (0...(row.appearances * bound)).contains(row.total),
                  row.matchIds.count == min(row.appearances, 25), Set(row.matchIds).count == row.matchIds.count,
                  row.matchIds.allSatisfy({ $0.range(of: #"^[1-9][0-9]{0,9}$"#, options: .regularExpression) != nil }),
                  previous.map({ $0.total >= row.total }) ?? true,
                  row.rank == (row.total == previous?.total ? previous?.rank : index + 1) else { return nil }
            previous = row
        }
        return snapshot
    }
}

public enum CricketStatsOutcome: Equatable, Sendable {
    case unavailable, snapshotUnavailable, unsupported, noRows, noBatting, noBattingAverage, noBattingHighest, noBowling, ambiguousPlayer
    case counts(count: Int, matches: Int, first: String, last: String, won: Int, lost: Int, drawn: Int, tied: Int, noResult: Int)

    case list(matches: Int, rows: [CricketMatchResult])
    case series(CricketSeriesSummary)
    case batting(CricketBattingSummary)
    case bowling(CricketBowlingSummary)
    case leaders(CricketLeaders)

    public static func parse(_ result: [String: Any]) -> Self {
        switch result["status"] as? String {
        case "unsupported": return .unsupported
        case "snapshot_unavailable": return .snapshotUnavailable
        case "no_matching_rows": return .noRows
        case "no_batting_data": return .noBatting
        case "no_batting_average": return .noBattingAverage
        case "no_batting_highest": return .noBattingHighest
        case "no_bowling_data": return .noBowling
        case "ambiguous_player": return .ambiguousPlayer
        case "snapshot_batting": return parseBatting(result)
        case "snapshot_bowling": return parseBatting(result, bowling: true)
        case "snapshot_leaders": return CricketLeaders.from(result).map(Self.leaders) ?? .unavailable
        case "snapshot_list": return parseList(result)
        case "snapshot_only":
            guard let count = result["count"] as? Int, let matches = result["matches"] as? Int, (1...6000).contains(matches),
                  (0...matches).contains(count), let first = result["first_date"] as? String, let last = result["last_date"] as? String,
                  first.count == 10, last.count == 10, first <= last, let rows = result["counts"] as? [String: Int] else { return .unavailable }
            let values = ["won", "lost", "drawn", "tied", "no_result"].compactMap { rows[$0] }
            guard values.count == 5, values.allSatisfy({ (0...matches).contains($0) }), values.reduce(0, +) == matches else { return .unavailable }
            if let raw = result["series"] {
                guard count == matches else { return .unavailable }
                return parseSeries(raw, matches: matches, first: first, last: last, values: values)
            }
            return .counts(count: count, matches: matches, first: first, last: last, won: values[0], lost: values[1],
                           drawn: values[2], tied: values[3], noResult: values[4])
        default: return .unavailable
        }
    }

    private static func parseBatting(_ raw: [String: Any], bowling: Bool = false) -> Self {
        let idPattern = #"^[1-9][0-9]{0,9}$"#
        let datePattern = #"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"#
        guard let name = raw["player"] as? String, (1...80).contains(name.unicodeScalars.count),
              !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              name.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }),
              let id = raw["player_id"] as? String, id.range(of: #"^[0-9a-f]{8}$"#, options: .regularExpression) != nil,
              let matches = raw["matches"] as? Int, (1...6000).contains(matches),
              let covered = raw[bowling ? "bowling_matches" : "batting_matches"] as? Int, (1...matches).contains(covered),
              let appearances = raw["appearances"] as? Int, (1...covered).contains(appearances),
              let runs = raw[bowling ? "wickets" : "runs"] as? Int, (0...(appearances * (bowling ? 20 : 6000))).contains(runs),
              let first = raw["first_date"] as? String, let last = raw["last_date"] as? String, first <= last,
              first.range(of: datePattern, options: .regularExpression) != nil,
              last.range(of: datePattern, options: .regularExpression) != nil,
              let ids = raw["match_ids"] as? [String], ids.count == min(appearances, 25), ids.count == Set(ids).count,
              ids.allSatisfy({ $0.range(of: idPattern, options: .regularExpression) != nil })
        else { return .unavailable }
        let outcomeFilter = raw["outcome_filter"] as? String
        guard outcomeFilter.map({ ["wins", "losses", "draws", "ties", "no-results"].contains($0) }) ?? (raw["outcome_filter"] == nil) else {
            return .unavailable
        }
        if bowling {
            return .bowling(.init(player: name, wickets: runs, matches: matches, bowlingMatches: covered,
                                  appearances: appearances, first: first, last: last, matchIDs: ids, outcomeFilter: outcomeFilter))
        }
        let dismissals = raw["dismissals"] as? Int, average = raw["average"] as? String
        if let dismissals {
            guard (0...(appearances * 2)).contains(dismissals) else { return .unavailable }
            if dismissals == 0 {
                guard raw["average"] is NSNull else { return .unavailable }
            } else {
                guard average?.range(of: #"^[0-9]{1,8}\.[0-9]{2}$"#, options: .regularExpression) != nil else { return .unavailable }
            }
        } else if raw["average"] != nil || raw["dismissals"] != nil {
            return .unavailable
        }
        var highest: CricketInningsHigh?
        if raw["highest_innings"] != nil || raw["highest_matches"] != nil || raw["highest_match_ids"] != nil {
            guard let score = raw["highest_innings"] as? Int, (0...min(6000, runs)).contains(score),
                  let count = raw["highest_matches"] as? Int, (1...appearances).contains(count),
                  let refs = raw["highest_match_ids"] as? [String], refs.count == min(count, 25), refs.count == Set(refs).count,
                  refs.allSatisfy({ $0.range(of: idPattern, options: .regularExpression) != nil }) else { return .unavailable }
            highest = CricketInningsHigh(runs: score, matches: count, matchIDs: refs)
        }
        return .batting(.init(player: name, runs: runs, matches: matches, battingMatches: covered,
                              appearances: appearances, first: first, last: last, matchIDs: ids,
                              dismissals: dismissals, average: average, highest: highest, outcomeFilter: outcomeFilter))
    }

    private static func parseSeries(_ raw: Any, matches: Int, first: String, last: String, values: [Int]) -> Self {
        let teamPattern = #"^[a-z][a-z .'-]{0,47}$"#
        let idPattern = #"^[1-9][0-9]{0,9}$"#
        guard let series = raw as? [String: Any], let label = series["label"] as? String,
              (1...120).contains(label.unicodeScalars.count), !label.trimmingCharacters(in: .whitespaces).isEmpty,
              label.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }),
              let team = series["team"] as? String, let opponent = series["opponent"] as? String, team != opponent,
              team.range(of: teamPattern, options: .regularExpression) != nil,
              opponent.range(of: teamPattern, options: .regularExpression) != nil,
              let ids = series["match_ids"] as? [String], ids.count == min(matches, 25), Set(ids).count == ids.count,
              ids.allSatisfy({ $0.range(of: idPattern, options: .regularExpression) != nil }) else { return .unavailable }
        return .series(.init(label: label, team: team, opponent: opponent, matches: matches, first: first, last: last,
                             won: values[0], lost: values[1], drawn: values[2], tied: values[3], noResult: values[4], matchIDs: ids))
    }

    private static func parseList(_ result: [String: Any]) -> Self {
        guard let matches = result["matches"] as? Int, (1...6000).contains(matches),
              let limit = result["limit"] as? Int, (1...25).contains(limit),
              let items = result["rows"] as? [[String: String]], items.count == min(matches, limit) else { return .unavailable }
        let labels = ["won": "Won", "lost": "Lost", "drawn": "Drawn", "tied": "Tied", "no_result": "No result"]
        let rows: [CricketMatchResult] = items.compactMap { item in
            guard let id = item["match"], id.range(of: #"^[1-9][0-9]{0,9}$"#, options: .regularExpression) != nil,
                  let date = item["date"], date.range(of: #"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"#, options: .regularExpression) != nil,
                  let outcome = item["outcome"].flatMap({ labels[$0] }) else { return nil }
            let places = [item["venue"], item["city"]].compactMap { $0 }
            guard places.allSatisfy({ (1...120).contains($0.unicodeScalars.count)
                && $0.unicodeScalars.allSatisfy { !CharacterSet.controlCharacters.contains($0) } }) else { return nil }
            return .init(id: id, date: date, outcome: outcome, venue: item["venue"], city: item["city"])
        }
        guard rows.count == items.count, Set(rows.map(\.id)).count == rows.count,
              rows.map(\.date) == rows.map(\.date).sorted(by: >) else { return .unavailable }
        return .list(matches: matches, rows: rows)
    }
}


public struct CricketImportSummary: Equatable, Sendable {
    public let matches: Int
    public let first: String
    public let last: String

    public static func parse(_ response: [String: Any]) -> Self? {
        let stamp = #"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"#
        guard response["status"] as? String == "imported",
              let count = response["matches"] as? Int, (1...6000).contains(count),
              let first = response["first_date"] as? String, first.range(of: stamp, options: .regularExpression) != nil,
              let last = response["last_date"] as? String, last.range(of: stamp, options: .regularExpression) != nil, first <= last
        else { return nil }
        return Self(matches: count, first: first, last: last)
    }
}
