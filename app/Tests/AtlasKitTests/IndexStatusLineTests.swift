import XCTest
@testable import AtlasKit

final class IndexStatusLineTests: XCTestCase {
    func testANearlyFullDiskIsSaidPlainlyWithWhatStillWorks() {
        let line = IndexStatusLine.text(["state": "building", "indexed": 40, "total": 90, "paused": "disk_pressure"])
        XCTAssertTrue(line.hasPrefix("Read 40 of 90."))
        XCTAssertTrue(line.contains("nearly out of space"))
        XCTAssertTrue(line.contains("still be searched"))
        XCTAssertFalse(line.contains("disk_pressure"))
    }

    func testEveryStateIsInPlainWordsAndNoCodeIsShown() {
        XCTAssertEqual(IndexStatusLine.text(["state": "idle", "indexed": 3, "total": 3]), "Read 3 of 3. Up to date.")
        XCTAssertEqual(IndexStatusLine.text(["state": "idle", "indexed": 2, "total": 3]), "Read 2 of 3. Some items could not be read.")
        XCTAssertEqual(IndexStatusLine.text(["state": "building", "indexed": 1, "total": 3, "paused": NSNull()]), "Read 1 of 3. Still reading your sources.")
        XCTAssertEqual(IndexStatusLine.text(["state": "needs_attention", "indexed": 2, "total": 3]), "Read 2 of 3. Some items could not be read.")
        XCTAssertEqual(IndexStatusLine.text(["state": "something_new", "indexed": 2, "total": NSNull()]), "Read 2.")
        for state in ["idle", "building", "rebuilding", "needs_attention"] {
            XCTAssertFalse(IndexStatusLine.text(["state": state, "indexed": 0, "total": 0]).contains(state))
        }
    }
}

extension IndexStatusLineTests {
    func testBoundedSnapshotIsNotUpToDateOrStillReading() throws {
        let wire: [String: Any] = [
            "state": "needs_attention", "indexed": 2, "total": NSNull(),
            "sources": [
                ["source_type": "calendar", "state": "needs_attention", "coverage_limited": true,
                 "indexed": 2, "total": 2, "pending": 0, "newest_indexed": NSNull()]
            ]
        ]
        XCTAssertEqual(IndexStatusLine.text(wire), "Read 2. Some sources limit how much Atlas can read.")
        let row = try XCTUnwrap(IndexSourceProgress.rows(wire, permitted: ["calendar"]).first)
        XCTAssertTrue(row.line.contains("The full source wasn’t read"))
        XCTAssertFalse(row.line.contains("queued"))
    }
}

extension IndexStatusLineTests {
    func testDocumentListingShowsKnownLimitAndWhatTheOwnerCanChange() throws {
        let wire: [String: Any] = ["sources": [
            ["source_type": "documents", "state": "needs_attention", "indexed": 10, "total": 10,
             "pending": 0, "coverage_limited": true, "listing_limit": 10]
        ]]
        let row = try XCTUnwrap(IndexSourceProgress.rows(wire, permitted: ["documents"]).first)
        XCTAssertTrue(row.line.contains("file limit is 10 items"))
        XCTAssertTrue(row.line.contains("choose a smaller Documents folder"))
        XCTAssertTrue(IndexSourceProgress.rows(wire, permitted: []).isEmpty)
    }
}

extension IndexStatusLineTests {
    func testCalendarLimitedWindowReportsItsScanDatesNotACompleteCalendar() throws {
        let wire: [String: Any] = ["sources": [
            ["source_type": "calendar", "state": "needs_attention", "indexed": 1, "total": 1,
             "pending": 0, "coverage_limited": true,
             "coverage_window": ["starts_at": "2026-07-22T12:00:00Z", "ends_at": "2027-10-20T12:00:00Z"]]
        ]]
        let row = try XCTUnwrap(IndexSourceProgress.rows(wire, permitted: ["calendar"]).first)
        XCTAssertTrue(row.line.contains("2026-07-22"))
        XCTAssertTrue(row.line.contains("2027-10-20"))
        XCTAssertTrue(row.line.contains("not across the whole calendar"))
    }
}
