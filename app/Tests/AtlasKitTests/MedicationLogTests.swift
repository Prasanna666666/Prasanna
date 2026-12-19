import XCTest
@testable import AtlasKit

final class MedicationLogTests: XCTestCase {
    func testDecodesDatedOwnerNoteAndRejectsDuplicateEntries() throws {
        let row = ["id": "entry-01", "recorded_at": "2026-10-12T08:00:00+00:00", "name": "Owner label", "note": "Owner note"]
        let log = try MedicationLog.decode(["entries": [row], "has_earlier": false])
        XCTAssertEqual(log.entries.first?.name, "Owner label")
        XCTAssertEqual(log.entries.first?.note, "Owner note")
        XCTAssertThrowsError(try MedicationLog.decode(["entries": [row, row], "has_earlier": false]))
    }
}
