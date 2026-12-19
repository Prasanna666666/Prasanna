import XCTest
@testable import AtlasKit

final class HealthImportSummaryTests: XCTestCase {
    func testMedicationSummaryUsesExactLabelsAndMostRecentRecordedNote() throws {
        let log = try MedicationLog.decode([
            "entries": [
                ["id": "3", "recorded_at": "2026-10-12T10:00:00Z", "name": "Example A", "note": ""],
                ["id": "2", "recorded_at": "2026-10-11T10:00:00Z", "name": "example a", "note": ""],
                ["id": "1", "recorded_at": "2026-10-10T10:00:00Z", "name": "Example A", "note": ""],
            ],
            "has_earlier": false,
        ])
        XCTAssertEqual(log.summary.map(\.label), ["Example A", "example a"])
        XCTAssertEqual(log.summary.map(\.noteCount), [2, 1])
        XCTAssertEqual(log.summary.first?.latestRecordedAt, log.entries.first?.recordedAt)
    }
}
