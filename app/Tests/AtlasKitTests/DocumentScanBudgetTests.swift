import XCTest
@testable import AtlasKit

final class DocumentScanBudgetTests: XCTestCase {
    func testExactBoundedSettingOrFailClosed() throws {
        var wire: [String: Any] = [
            "source_type": "documents", "limit": 100, "minimum": 100, "maximum": 20_000,
            "directory_maximum": 50_000, "refresh_pending": true,
        ]
        let valid = try XCTUnwrap(DocumentScanBudget(wire, requested: 100))
        XCTAssertTrue(valid.refreshPending)
        XCTAssertEqual(valid.directoryMaximum, 50_000)
        XCTAssertNil(DocumentScanBudget(wire, requested: 200))
        wire["limit"] = 100.25
        XCTAssertNil(DocumentScanBudget(wire))
        wire["limit"] = 100
        wire["refresh_pending"] = 1
        XCTAssertNil(DocumentScanBudget(wire))
        wire["refresh_pending"] = true
        wire["source_type"] = "mail"
        XCTAssertNil(DocumentScanBudget(wire))
    }
}
