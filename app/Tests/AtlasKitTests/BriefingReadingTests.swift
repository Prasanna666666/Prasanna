import Foundation
import XCTest
@testable import AtlasKit

final class BriefingReadingTests: XCTestCase {
    func testPlannedBillShowsOwnerDateAndDoesNotCallAChangedItemPaid() throws {
        let response: [String: Any] = ["latest": [
            "generated_at": "2026-12-15T07:30:00Z",
            "sections": [["area": "planned_bills", "state": "ready", "resolved": 1,
                          "items": [["id": "test-item", "title": "Review planned bill", "kind": "bill_due",
                                     "priority": "normal", "at": "2026-12-16", "new": false]]]]
        ]]
        let section = try XCTUnwrap(try Briefing.decodeLatest(response)?.sections.first)
        XCTAssertEqual(section.notice, "One earlier item is no longer listed.")
        XCTAssertEqual(section.items.first?.detail, "Date you entered: 2026-12-16")
        XCTAssertTrue(section.items.first?.previouslyShown == true)
    }
}
