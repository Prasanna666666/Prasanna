import XCTest
@testable import AtlasKit

final class MemoryRecallIntentTests: XCTestCase {
    func testExplicitMemoriesGoToLookupButOrdinaryQuestionsKeepTheirScope() {
        XCTAssertEqual(MemoryRecallIntent.topic(from: " What do you remember about my desk? "), "my desk")
        XCTAssertEqual(MemoryRecallIntent.topic(from: "Memory: locker"), "locker")
        XCTAssertEqual(MemoryRecallIntent.topic(from: "What have you saved about 京都?"), "京都")
        XCTAssertNil(MemoryRecallIntent.topic(from: "What is my flight number?"))
        XCTAssertNil(MemoryRecallIntent.topic(from: "What do you remember about ?"))
        XCTAssertNil(MemoryRecallIntent.topic(from: "Memory: first\nsecond"))
        XCTAssertNil(MemoryRecallIntent.topic(from: "Memory: " + String(repeating: "x", count: 201)))
    }

    func testFractionalExpiryIsKeptForHidingAnOpenRecallResult() {
        let item = MemoryOutcome.item(["memory_id": "mem-fixture", "version": 1, "text": "Test",
                                       "expires_at": "2027-01-01T10:00:00.250+00:00"])
        XCTAssertNotNil(item?.expiresAt)
        XCTAssertEqual(item?.expiryLine, "Atlas forgets this on 2027-01-01.")
    }
    func testOrdinaryQuestionCanBeScopedToSavedFactsOnlyWhenTheOwnerChoosesIt() {
        let prompt = "What’s my toolbox combination?"
        XCTAssertNil(MemoryRecallIntent.topic(from: prompt))
        XCTAssertEqual(MemoryRecallIntent.selectedTopic(from: prompt), "toolbox combination")
        XCTAssertEqual(MemoryRecallIntent.selectedTopic(from: "What do you remember about locker?"), "locker")
        XCTAssertNil(MemoryRecallIntent.selectedTopic(from: "one\ntwo"))
    }
}
