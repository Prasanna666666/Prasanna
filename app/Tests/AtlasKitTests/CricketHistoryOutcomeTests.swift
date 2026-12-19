import AtlasKit
import XCTest

final class CricketHistoryOutcomeTests: XCTestCase {
    func testSnapshotFailsClosedAndPreservesStaleness() {
        let response: [String: Any] = ["answer": [
            "covered_from": "2011-12-01", "covered_through": "2026-12-08",
            "coverage_source": "https://www.cricket.com.au/news/4620054", "stale": true,
            "match": ["winner": "NZ", "opponent": "AUS", "completed": "2011-12-12", "venue": "Hobart",
                      "margin": "7 runs", "source": "https://archive.nzc.nz/Scorecards/346/346454.html"],
        ]]
        guard case .historical(let answer) = CricketHistoryOutcome.parse(response) else { return XCTFail("Missing snapshot") }
        XCTAssertTrue(answer.stale)
        XCTAssertEqual(answer.match?.summary, "New Zealand beat Australia by 7 runs at Hobart on 2011-12-12.")
        XCTAssertEqual(CricketHistoryOutcome.parse(["answer": NSNull()]), .unsupported)
        var row = response["answer"] as! [String: Any]
        row["coverage_source"] = "file:///unexpected"
        XCTAssertEqual(CricketHistoryOutcome.parse(["answer": row]), .unavailable)
    }
}
