import XCTest
@testable import AtlasKit

final class CricketStatsTests: XCTestCase {
    func testListShowsOnlyTheRequestedTailAndRejectsDuplicateEvidenceIDs() {
        let first = ["match": "35", "date": "2023-08-03", "outcome": "lost", "venue": "Synthetic Oval", "city": "Athénée"]
        let second = ["match": "22", "date": "2022-10-10", "outcome": "drawn"]
        let metadata: [String: Any] = ["status": "snapshot_list", "matches": 4, "limit": 2]
        let reply = metadata.merging(["rows": [first, second]]) { _, new in new }
        guard case .list(let matches, let rows) = CricketStatsOutcome.parse(reply) else { return XCTFail("expected list") }
        XCTAssertEqual(matches, 4)
        XCTAssertEqual(rows.map(\.id), ["35", "22"])
        XCTAssertEqual(rows.map(\.outcome), ["Lost", "Drawn"])
        XCTAssertEqual(rows[0].venue, "Synthetic Oval")
        XCTAssertEqual(rows[0].city, "Athénée")
        XCTAssertNil(rows[1].venue)
        XCTAssertEqual(CricketStatsOutcome.parse(metadata.merging(["rows": [first, first]]) { _, new in new }), .unavailable)
    }
}

extension CricketStatsTests {
    func testSeriesSummaryRequiresExactDistinctArchiveMatchReferences() {
        let reply: [String: Any] = [
            "status": "snapshot_only", "count": 2, "matches": 2, "first_date": "2020-12-14", "last_date": "2021-01-20",
            "counts": ["won": 1, "lost": 0, "drawn": 1, "tied": 0, "no_result": 0]
        ]
        let series: [String: Any] = ["label": "Synthetic Trophy", "team": "india", "opponent": "australia", "match_ids": ["7", "5"]]
        guard case .series(let parsed) = CricketStatsOutcome.parse(reply.merging(["series": series]) { _, new in new })
        else { return XCTFail("expected series summary") }
        XCTAssertEqual(parsed.won, 1)
        XCTAssertEqual(parsed.drawn, 1)
        XCTAssertEqual(parsed.matchIDs, ["7", "5"])
        let duplicate = series.merging(["match_ids": ["7", "7"]]) { _, new in new }
        XCTAssertEqual(CricketStatsOutcome.parse(reply.merging(["series": duplicate]) { _, new in new }), .unavailable)
    }
    func testBattingSnapshotSeparatesArchiveCoverageAndRejectsInvalidTotals() {
        var reply: [String: Any] = [
            "status": "snapshot_batting", "player": "Virat Kohli", "player_id": "abcdef43",
            "matches": 3, "batting_matches": 2, "appearances": 2, "runs": 12,
            "first_date": "2021-01-19", "last_date": "2021-12-01", "match_ids": ["44", "43"],
        ]
        guard case .batting(let parsed) = CricketStatsOutcome.parse(reply) else { return XCTFail("expected batting") }
        XCTAssertEqual(parsed.runs, 12)
        XCTAssertEqual(parsed.battingMatches, 2)
        XCTAssertEqual(parsed.matches, 3)
        reply["batting_matches"] = 4
        XCTAssertEqual(CricketStatsOutcome.parse(reply), .unavailable)
        XCTAssertEqual(CricketStatsOutcome.parse(["status": "no_batting_data"]), .noBatting)
        XCTAssertEqual(CricketStatsOutcome.parse(["status": "ambiguous_player"]), .ambiguousPlayer)
    }
}

extension CricketStatsTests {
    func testBowlingSnapshotNeverTreatsMissingCoverageAsZeroWickets() throws {
        XCTAssertEqual(CricketStatsOutcome.parse(["status": "no_bowling_data"]), .noBowling)
        let parsed = CricketStatsOutcome.parse([
            "status": "snapshot_bowling", "player": "A Bowler", "player_id": "aa000001", "wickets": 1,
            "matches": 2, "bowling_matches": 1, "appearances": 1,
            "first_date": "2024-01-01", "last_date": "2024-01-01", "match_ids": ["9001"],
        ])
        guard case .bowling(let row) = parsed else { return XCTFail("Expected a bowling tally") }
        XCTAssertEqual(row.bowlingMatches, 1)
        XCTAssertEqual(row.wickets, 1)
    }

    func testSnapshotAverageRequiresARealDenominatorAndLeavesNotOutUndefined() {
        var reply: [String: Any] = [
            "status": "snapshot_batting", "player": "Fixture Batter", "player_id": "abcdef43",
            "matches": 2, "batting_matches": 2, "appearances": 2, "runs": 14, "dismissals": 2,
            "average": "7.00", "first_date": "2021-01-19", "last_date": "2022-01-20", "match_ids": ["45", "43"],
        ]
        guard case .batting(let parsed) = CricketStatsOutcome.parse(reply) else { return XCTFail("expected average") }
        XCTAssertEqual(parsed.average, "7.00")
        reply["dismissals"] = 0
        XCTAssertEqual(CricketStatsOutcome.parse(reply), .unavailable)
        reply["average"] = NSNull()
        guard case .batting(let notOut) = CricketStatsOutcome.parse(reply) else { return XCTFail("expected no dismissals") }
        XCTAssertNil(notOut.average)
        XCTAssertEqual(notOut.dismissals, 0)
    }
}
