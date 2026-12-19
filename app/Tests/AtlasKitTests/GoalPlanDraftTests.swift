import XCTest
@testable import AtlasKit

final class GoalPlanDraftTests: XCTestCase {
    func testReadOnlyDraftBoundsAndIncludesExactOwnerInputs() throws {
        let draft = try XCTUnwrap(GoalPlanDraft.question(goal: " Compare apartments ", constraints: "Budget €400,000"))
        XCTAssertTrue(draft.contains("Do not execute anything."))
        XCTAssertTrue(draft.contains("Goal: Compare apartments"))
        XCTAssertTrue(draft.contains("Constraints: Budget €400,000"))
        XCTAssertNil(GoalPlanDraft.question(goal: " ", constraints: "Budget"))
        XCTAssertNil(GoalPlanDraft.question(goal: String(repeating: "a", count: 401), constraints: ""))
        XCTAssertNil(GoalPlanDraft.question(goal: "Move", constraints: "bad\0text"))
    }
}
