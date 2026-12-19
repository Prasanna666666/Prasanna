import Foundation
import XCTest
@testable import AtlasKit

final class AppleAccountContextTests: XCTestCase {
    func testOnlyAnUnchangedKnownContextOrFirstCleanSetupAvoidsReview() {
        let accountA = Data(repeating: 1, count: 32)
        let accountB = Data(repeating: 2, count: 32)
        XCTAssertFalse(AppleAccountContext.requiresReview(previous: accountA, current: accountA, existingSetup: true))
        XCTAssertTrue(AppleAccountContext.requiresReview(previous: accountA, current: accountB, existingSetup: true))
        XCTAssertTrue(AppleAccountContext.requiresReview(previous: accountA, current: nil, existingSetup: true))
        XCTAssertTrue(AppleAccountContext.requiresReview(previous: nil, current: accountA, existingSetup: true))
        XCTAssertFalse(AppleAccountContext.requiresReview(previous: nil, current: accountA, existingSetup: false))
    }
}
