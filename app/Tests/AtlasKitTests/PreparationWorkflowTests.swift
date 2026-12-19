import Foundation
import XCTest
@testable import AtlasKit

final class PreparationWorkflowTests: XCTestCase {
    func testFrozenDraftKeepsRequestAcrossRepeatedChecks() throws {
        let start = Date(timeIntervalSince1970: 100)
        let workflow = try XCTUnwrap(PreparationWorkflow(title: " Visit ", note: " Pack cables ", start: start, end: start.addingTimeInterval(3600)))
        let first = workflow.body
        XCTAssertEqual(first, workflow.body)
        XCTAssertEqual(first["title"], "Visit")
        XCTAssertEqual(first["note"], "Pack cables")
        XCTAssertEqual(first["request_key"]?.count, 32)
        XCTAssertNil(PreparationWorkflow(title: "Visit", note: "Pack", start: start, end: start))
    }

    func testSuccessRequiresBothReceipts() {
        func decoded(_ records: [String]) -> PreparationWorkflow.Result {
            .parse(["status": "completed", "confirmed": records, "reversed": [], "unreversed": [], "uncertain": []])
        }
        guard case .unconfirmed = decoded(["calendar.create"]) else { return XCTFail("Partial confirmation cannot count as saved") }
        guard case .saved = decoded(["calendar.create", "notes.create"]) else { return XCTFail("Both records confirmed") }
    }
}

extension PreparationWorkflowTests {
    func testAThirdRequestedRecordRequiresItsOwnReceiptAndReportsPartialReversal() throws {
        let start = Date(timeIntervalSince1970: 100)
        let workflow = try XCTUnwrap(PreparationWorkflow(title: "Visit", note: "Pack", start: start, end: start.addingTimeInterval(3600),
                                                        followUpOn: "2026-12-20"))
        XCTAssertEqual(workflow.body["follow_up_on"], "2026-12-20")
        let records = ["calendar.create", "notes.create"]
        let missingThird: [String: Any] = ["status": "completed", "confirmed": records, "reversed": [], "unreversed": [], "uncertain": []]
        guard case .unconfirmed = PreparationWorkflow.Result.parse(missingThird, expected: workflow.expectedActions)
        else { return XCTFail("The follow-up must have a receipt") }
        let failed: [String: Any] = ["status": "failed_partial", "confirmed": records, "reversed": ["calendar.create"],
                                      "unreversed": ["notes.create"], "uncertain": []]
        guard case .partial(let report) = PreparationWorkflow.Result.parse(failed, expected: workflow.expectedActions)
        else { return XCTFail("Expected per-record reversal details") }
        XCTAssertEqual(report.reversed, ["calendar.create"])
        XCTAssertEqual(report.notConfirmedReversed, ["notes.create"])
        XCTAssertEqual(report.outcomeUnknown, [])
    }
}
