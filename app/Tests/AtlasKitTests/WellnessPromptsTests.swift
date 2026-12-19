import XCTest
@testable import AtlasKit

final class WellnessPromptsTests: XCTestCase {
    func testPromptsOnlyFillAnEmptyDraftAndPreserveRevision() throws {
        var plan = try WellnessPlan.decode(["revision": 7, "meals": "My existing menu", "fitness": ""])
        plan.addPrompts(.meals)
        plan.addPrompts(.movement)
        XCTAssertEqual(plan.meals, "My existing menu")
        XCTAssertTrue(plan.fitness.contains("Limits or advice I already follow:"))
        XCTAssertEqual(plan.revision, 7)
        XCTAssertTrue(plan.valid)
        let before = plan
        plan.addPrompts(.movement)
        XCTAssertEqual(plan, before)
    }
}
