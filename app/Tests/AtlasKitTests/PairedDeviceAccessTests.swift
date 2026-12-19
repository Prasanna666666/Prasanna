import Foundation
import XCTest
@testable import AtlasKit

final class PairedDeviceAccessTests: XCTestCase {
    let stamp = "2026-03-01T10:00:00Z"

    func testInventoryDoesNotConfuseAnUnreadableReceiptWithActiveAccess() throws {
        let row: [String: Any] = ["device_id": "test-phone-001", "label": "", "paired_at": stamp, "revoked_at": NSNull()]
        let active = try XCTUnwrap(PairedDeviceAccess.decode([row]).first)
        XCTAssertEqual(active.label, "Unnamed device")
        XCTAssertFalse(active.revoked)
        let removed = row.merging(["revoked_at": stamp]) { _, after in after }
        XCTAssertTrue(try XCTUnwrap(PairedDeviceAccess.decode([removed]).first).revoked)
        XCTAssertThrowsError(try PairedDeviceAccess.decode([row, row]))
        XCTAssertThrowsError(try PairedDeviceAccess.decode([row.merging(["revoked_at": false]) { _, after in after }]))
    }
}

extension PairedDeviceAccessTests {
    func testExplicitRevocationWinsEvenWhenItsDisplayTimestampCouldNotBeSaved() throws {
        let row: [String: Any] = ["device_id": "phone-device-1", "label": "Example", "paired_at": "2026-12-01T11:00:00Z",
                                  "revoked_at": NSNull(), "revoked": true]
        let revoked = try XCTUnwrap(PairedDeviceAccess.decode([row]).first)
        XCTAssertTrue(revoked.revoked)
        XCTAssertNil(revoked.revokedAt)
        let inconsistent = row.merging(["revoked": false, "revoked_at": "2026-12-02T11:00:00Z"]) { _, new in new }
        XCTAssertThrowsError(try PairedDeviceAccess.decode([inconsistent]))
    }
}
