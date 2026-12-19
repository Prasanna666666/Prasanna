import XCTest
@testable import AtlasKit

final class WithdrawalHoldTests: XCTestCase {
    func testOnlyExactGrantIDsAreHeldAndMalformedSnapshotsCannotClearThem() {
        let revoked = "g" + String(repeating: "a", count: 24)
        let active = "g" + String(repeating: "b", count: 24)
        let unknown = "g" + String(repeating: "c", count: 24)
        XCTAssertEqual(WithdrawalHold.ids([revoked, revoked, active, revoked + "\n", "health", ""]), Set([revoked, active]))
        let activeIDs = WithdrawalHold.active(in: [
            ["grant_id": revoked, "revoked": true],
            ["grant_id": active, "revoked": false],
        ])
        XCTAssertEqual(activeIDs, Set([active]))
        XCTAssertNil(WithdrawalHold.active(in: [["grant_id": unknown]]))
        XCTAssertNil(WithdrawalHold.active(in: [["grant_id": "invalid", "revoked": true]]))
        XCTAssertEqual(WithdrawalHold.active(in: []), Set<String>())
    }
}
