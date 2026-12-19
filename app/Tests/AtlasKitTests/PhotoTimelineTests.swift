import Foundation
import XCTest
@testable import AtlasKit

final class PhotoTimelineTests: XCTestCase {
    func testOlderIdentityWindowIsAnExactSecondAcrossTheAutumnClockChange() throws {
        let when = try XCTUnwrap(ISO8601DateFormatter().date(from: "2001-10-28T00:59:59Z"))
        let row = PhotoTimeline.Row(id: "p000000000000000000000001", takenAt: when, month: "2001-10", day: "2001-10-28",
                                    kind: "photo", size: "20x20", favourite: true)
        let range = PhotoTimeline.identityWindow(for: row)
        XCTAssertTrue(range.contains(when))
        XCTAssertTrue(range.contains(when.addingTimeInterval(0.9)))
        XCTAssertFalse(range.contains(when.addingTimeInterval(1)))
        XCTAssertFalse(range.contains(when.addingTimeInterval(3600)))
    }

    func testPreviewTokenMatchesCoreRecordWithoutExposingNativeIdentifier() {
        XCTAssertEqual(PhotoTimeline.previewID(localIdentifier: "01234567-89AB-CDEF/L0/001"), "pc69843226c1fb371d53ffe02")
        XCTAssertNotEqual(PhotoTimeline.previewID(localIdentifier: "01234567-89AB-CDEF/L0/001"), PhotoTimeline.previewID(localIdentifier: "01234567-89AB-CDEF_L0_001"))
        XCTAssertNil(PhotoTimeline.previewID(localIdentifier: ""))
    }

    func testKeepsTheDayAndMonthInUTCAndDoesNotInventEmptyCoverage() throws {
        let row: [String: Any] = ["id": "p123", "taken_at": "2026-10-12T00:01:00+00:00", "kind": "video",
                                  "size": "1920x1080", "favourite": true]
        let payload: [String: Any] = ["state": "metadata_snapshot", "total_in_snapshot": 1, "latest": [row],
            "months": [["month": "2026-10", "photos": 0, "videos": 1]]]
        let result = try PhotoTimeline.decode(payload)
        XCTAssertEqual(result.rows.first?.day, "2026-10-12")
        XCTAssertEqual(result.rows.first?.month, "2026-10")
        XCTAssertEqual(result.months.first?.videos, 1)
        XCTAssertThrowsError(try PhotoTimeline.decode(["state": "unavailable"]))
        XCTAssertTrue(result.matches(month: "2026-10", kind: "video", favourites: true))
        XCTAssertFalse(result.matches(month: "2026-09", kind: "video", favourites: true))
        XCTAssertFalse(result.matches(month: "2026-10", kind: "photo", favourites: false))
        var invalid = row
        invalid["taken_at"] = "2026-10-12T00:01:00+03:00"
        var invalidPayload = payload
        invalidPayload["latest"] = [invalid]
        XCTAssertThrowsError(try PhotoTimeline.decode(invalidPayload))
    }
}
