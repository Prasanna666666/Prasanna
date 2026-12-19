import XCTest
@testable import AtlasKit

final class PhoneHandoffTests: XCTestCase {
    func testRowsPreserveExistingTaskIdentityAndNeverAssumeAnUnknownPhase() throws {
        let row = ["task_id": "task-existing", "question": "One shared question", "state": "queued",
                   "expires_at": "2026-12-14T20:10:00+00:00"]
        let offers = try PhoneHandoff.list(["handoffs": [row], "more": false])
        XCTAssertEqual(offers.first?.id, "task-existing")
        XCTAssertEqual(offers.first?.phase, .waiting)
        XCTAssertThrowsError(try PhoneHandoff.list(["handoffs": [row.merging(["state": "mystery"]) { _, rhs in rhs }]]))
    }
}
