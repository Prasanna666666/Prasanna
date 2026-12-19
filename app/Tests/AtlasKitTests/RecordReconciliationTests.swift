import XCTest
@testable import AtlasKit

final class RecordReconciliationTests: XCTestCase {
    func testExactReplicaIsCountedOnceButConflictingStableIDIsExcluded() throws {
        let original: [String: Any] = ["id": "one", "title": "Example A", "date": "2026-12-17", "version": 1, "fields": ["note": "Sample"]]
        let other: [String: Any] = ["id": "two", "title": "Example B", "date": "2026-12-16", "version": 1, "fields": [:]]
        switch RecordsOutcome.from(["records": [original, original, other]]) {
        case .loaded(let records): XCTAssertEqual(records.map(\.id), ["one", "two"])
        default: XCTFail("Expected an exact replica to count once")
        }
        let replaced = original.merging(["version": 2]) { _, fresh in fresh }
        switch RecordsOutcome.from(["records": [original, replaced, other]]) {
        case .partial(let records, let warning):
            XCTAssertEqual(records.map(\.id), ["two"])
            XCTAssertTrue(warning.contains("conflicting versions"))
        default: XCTFail("Expected a conflict without a guessed version")
        }
    }

    func testSharedInventoryReferenceDoesNotEraseOrMergeOriginals() throws {
        let left = OwnRecord(id: "a", title: "Item", date: "2026-12-16", version: 1,
                             fields: ["serial_ref": "SN-41", "location": "left"])
        let right = OwnRecord(id: "b", title: "Item", date: "2026-12-16", version: 3,
                              fields: ["serial_ref": "SN-41", "location": "right"])
        let other = OwnRecord(id: "c", title: "Item", date: "2026-12-16", version: 1,
                              fields: ["serial_ref": "SN41", "location": "left"])
        let groups = RecordReconciliation.inspect([left, right, other], domain: .inventory)
        let result = try XCTUnwrap(groups.first)
        XCTAssertEqual(result.records, [left, right])
        XCTAssertEqual(result.differingFields, ["location"])
        XCTAssertEqual(groups.count, 1)
        XCTAssertTrue(RecordReconciliation.inspect([left, right], domain: .travel).isEmpty)
    }
}
