import Foundation
import XCTest
@testable import AtlasKit

final class AnswerSourceCoverageTests: XCTestCase {
    func testCoverageShowsPerSourceCountsAndMakesThemPartOfWithdrawalScope() {
        let view = AnswerView(["coverage": ["state": "indexing", "searched": 1, "total": 4,
                                           "sources": [["source_type": "documents", "state": "indexing", "searched": 1, "total": 4]]]])
        XCTAssertTrue(view.sourceCoverageLines.first?.contains("1 of 4 indexed") ?? false)
        XCTAssertEqual(view.sourceTypes, ["documents"])
        XCTAssertTrue(Withdrawal.hides(view, withdrawn: ["documents"]))
    }
}
