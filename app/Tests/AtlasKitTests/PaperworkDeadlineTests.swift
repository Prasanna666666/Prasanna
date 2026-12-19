import XCTest
@testable import AtlasKit

final class PaperworkDeadlineTests: XCTestCase {
    func testCountsAreExactAndEmptyIsNotAWarning() {
        XCTAssertNil(PaperworkDeadlineCounts(["overdue": 0, "today": 0, "next_seven_days": 0])?.headline)
        XCTAssertEqual(PaperworkDeadlineCounts(["overdue": 2, "today": 1, "next_seven_days": 3])?.headline,
                       "Paperwork: 2 overdue, 1 due today, 3 due in the next 7 days")
        XCTAssertNil(PaperworkDeadlineCounts(["overdue": -1, "today": 0, "next_seven_days": 0]))
        XCTAssertNil(PaperworkDeadlineCounts(["overdue": 1, "today": 0, "next_seven_days": 0, "other": 1]))
    }
}
