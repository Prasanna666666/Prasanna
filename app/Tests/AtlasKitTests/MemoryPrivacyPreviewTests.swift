import XCTest
@testable import AtlasKit

final class MemoryPrivacyPreviewTests: XCTestCase {
    func testRevalidationRequiresSameMembershipAndCoverage() throws {
        let ids = (1000..<1100).map { "memory-\($0)" }
        let original = try MemoryPrivacyPreview(["memory_ids": ids, "truncated": true])
        let reordered = try MemoryPrivacyPreview(["memory_ids": Array(ids.reversed()), "truncated": true])
        let exhaustive = try MemoryPrivacyPreview(["memory_ids": ids, "truncated": false])
        let changed = try MemoryPrivacyPreview(["memory_ids": Array(ids.dropFirst()) + ["memory-new"], "truncated": true])
        XCTAssertTrue(reordered.matches(original))
        XCTAssertFalse(exhaustive.matches(original))
        XCTAssertFalse(changed.matches(original))
    }
}
