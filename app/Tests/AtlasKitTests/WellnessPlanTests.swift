import XCTest
@testable import AtlasKit

final class WellnessPlanTests: XCTestCase {
    func testPlanUsesTwoPrivateBoundedFieldsAndRevision() throws {
        let plan = try WellnessPlan.decode(["revision": 3, "meals": "Owner's meals", "fitness": ""])
        XCTAssertTrue(plan.valid)
        XCTAssertEqual(plan.revision, 3)
        XCTAssertEqual(plan.meals, "Owner's meals")
        XCTAssertFalse(WellnessPlan.validText(String(repeating: "界", count: 3_000)))
        XCTAssertFalse(WellnessPlan.validText("text\0remainder"))
        XCTAssertThrowsError(try WellnessPlan.decode(["revision": -1, "meals": "", "fitness": ""]))
        XCTAssertThrowsError(try WellnessPlan.decode(["revision": 0, "meals": ""]))
    }
}
