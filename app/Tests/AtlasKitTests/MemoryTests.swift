import XCTest
@testable import AtlasKit

final class MemoryTests: XCTestCase {
    private func record(_ extra: [String: Any] = [:]) -> [String: Any] {
        var value: [String: Any] = [
            "memory_id": "mem-0123456789abcdef", "text": "The synthetic gym locker code is 9902", "provenance": ["kind": "owner_correction"], "confidence": "confirmed",
            "version": 2, "created_at": "2026-11-20T12:00:00+00:00", "updated_at": "2026-11-21T12:00:00+00:00", "expires_at": NSNull(),
            "history": [["version": 1, "text": "The synthetic gym locker code is 4417", "provenance": ["kind": "source", "source_id": "doc-0001", "location": "page 2"],
                         "confidence": "likely", "replaced_at": "2026-11-21T12:00:00+00:00"]],
        ]
        for (key, item) in extra { value[key] = item }
        return value
    }

    func testACorrectedMemoryShowsTheCurrentValueAndTheEarlierOneWithWhereItCameFrom() {
        guard case .loaded(let items) = MemoryOutcome.listing(["items": [record()], "truncated": false]) else { return XCTFail() }
        XCTAssertEqual(items.count, 1)
        let item = items[0]
        XCTAssertEqual(item.text, "The synthetic gym locker code is 9902")
        XCTAssertEqual(item.version, 2)
        XCTAssertEqual(item.sourceLine, "You corrected this.")
        XCTAssertEqual(item.confidenceLine, "You confirmed this.")
        XCTAssertEqual(item.expiryLine, "Atlas keeps this until you delete it.")
        XCTAssertEqual(item.historyLines, ["Earlier until 2026-11-21: \u{201C}The synthetic gym locker code is 4417\u{201D}. Taken from one of your files (page 2)."])
    }

    func testExpiryEmptyTruncatedAndMalformedListsAreSaidPlainly() {
        guard case .loaded(let items) = MemoryOutcome.listing(["items": [record(["expires_at": "2026-12-31T00:00:00+00:00"])], "truncated": false]) else { return XCTFail() }
        XCTAssertEqual(items[0].expiryLine, "Atlas forgets this on 2026-12-31.")
        guard case .empty = MemoryOutcome.listing(["items": [], "truncated": false]) else { return XCTFail() }
        guard case .partial(_, let note) = MemoryOutcome.listing(["items": [record()], "truncated": true]) else { return XCTFail() }
        XCTAssertTrue(note.hasPrefix("More memories match"))
        guard case .unavailable(.unknownState) = MemoryOutcome.listing([:]) else { return XCTFail() }
        guard case .unavailable(.unknownState) = MemoryOutcome.listing(["items": [["text": "no id"]]]) else { return XCTFail() }  // half a memory is never shown
    }

    func testEveryKindLevelAndRefusalIsInWordsAndNoCodeReachesTheScreen() {
        let words = ["owner_statement", "owner_correction", "source", "something_new"].map { MemoryOutcome.provenanceWords(["kind": $0]) }
            + ["confirmed", "likely", "uncertain", "something_new"].map { MemoryOutcome.confidenceWords($0) }
            + ["conflict", "not_found", "invalid_request", "forbidden"].map { MemoryOutcome.errorMessage(AtlasError.core(code: $0)) }
        for text in words {
            XCTAssertFalse(text.isEmpty)
            XCTAssertFalse(text.contains("_"), "\(text) must not leak a code to the screen")
        }
        XCTAssertEqual(MemoryOutcome.provenanceWords(["kind": "owner_statement"]), "You told Atlas this.")
        XCTAssertTrue(MemoryOutcome.errorMessage(AtlasError.core(code: "conflict")).contains("changed since you looked"))
        XCTAssertEqual(MemoryOutcome.errorMessage(AtlasError.core(code: "forbidden")), "Only your Mac can see and change what Atlas remembers.")
    }

    func testADeletionReceiptAndTheAuditSayWhatHappenedWithoutTheContent() {
        let receipt: [String: Any] = ["deleted": ["mem-0123456789abcdef", "mem-1123456789abcdef"], "not_found": ["mem-2123456789abcdef"], "deleted_at": "2026-11-22T09:00:00+00:00",
                                      "versions_removed": 3, "residual_copies": "none"]
        XCTAssertEqual(MemoryOutcome.deletionMessage(receipt), "Deleted 2 memories and every earlier version. No copy is kept anywhere else. 1 was already gone.")
        XCTAssertEqual(MemoryOutcome.deletionMessage(["deleted": [], "not_found": ["mem-2123456789abcdef"], "residual_copies": "none"]), "Nothing was deleted. 1 was already gone.")
        let audit: [String: Any] = ["items": [["memory_id": "mem-0123456789abcdef", "deleted_at": "2026-11-22T09:00:00+00:00", "versions_removed": 2, "reason": "owner_request"],
                                              ["memory_id": "mem-1123456789abcdef", "deleted_at": "2026-11-21T00:00:00+00:00", "versions_removed": 1, "reason": "expired"]],
                                    "truncated": false]
        XCTAssertEqual(MemoryOutcome.deletionLines(audit), ["You deleted a memory on 2026-11-22.", "A memory was forgotten on 2026-11-21 because it expired."])
        XCTAssertEqual(MemoryOutcome.deletionLines(["items": [], "truncated": false]), ["No memory has been deleted."])
    }
}
