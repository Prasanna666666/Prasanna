import XCTest
@testable import AtlasKit

final class BulkChangeTests: XCTestCase {
    private let digest = String(repeating: "a", count: 64)

    private func preview(count: Int = 2) -> [String: Any] {
        [
            "preview_id": "0123456789abcdef", "domain": "notes", "kind": "rename", "count": count, "set_digest": digest, "expires_at": "2026-11-01T00:10:00+00:00",
            "items": [
                ["id": "n1", "version": 1, "title": "Trip draft: Lisbon", "before": "Trip draft: Lisbon", "after": "Trip: Lisbon"],
                ["id": "n2", "version": 1, "title": "Trip draft: Porto", "before": "Trip draft: Porto", "after": "Trip: Porto"],
            ],
            "not_affected": [["id": "n3", "code": "no_change"], ["id": "n9", "code": "not_found"]],
        ]
    }

    func testThePreviewShowsEveryItemTheExactCountAndWhatIsLeftAloneInPlainWords() {
        guard let p = BulkPreview.from(preview()) else { return XCTFail("expected a preview") }
        XCTAssertEqual(p.count, 2)
        XCTAssertEqual(p.items.map(\.line), ["Trip draft: Lisbon → Trip: Lisbon", "Trip draft: Porto → Trip: Porto"])
        XCTAssertEqual(p.confirmTitle, "Rename 2 notes")
        XCTAssertTrue(p.canConfirm)
        XCTAssertEqual(p.leftAlone.map(\.reason), ["It would not change.", "It no longer exists."])
        XCTAssertEqual(p.executeBody["count"] as? Int, 2)
        XCTAssertEqual(p.executeBody["set_digest"] as? String, digest)
    }

    func testAPreviewWhoseListAndCountDisagreeIsNotConfirmable() {
        XCTAssertNil(BulkPreview.from(preview(count: 3)))
        XCTAssertNil(BulkPreview.from([:]))
    }

    func testBulkPreviewMustMatchAreaActionAndEverySelectedRecord() throws {
        let result = try XCTUnwrap(BulkPreview.from(preview()))
        XCTAssertTrue(result.matches(domain: .notes, kind: .rename, selected: ["n1", "n2", "n3", "n9"]))
        XCTAssertFalse(result.matches(domain: .calendar, kind: .rename, selected: ["n1", "n2", "n3", "n9"]))
        XCTAssertFalse(result.matches(domain: .notes, kind: .archive, selected: ["n1", "n2", "n3", "n9"]))
        XCTAssertFalse(result.matches(domain: .notes, kind: .rename, selected: ["n1", "n2", "n3", "another"]))
    }

    func testOutcomesAreToldHonestlyItemByItemAndNeverAsRawCodes() {
        let partial = BulkChange.summary(
            ["status": "partial", "code": "", "bulk_id": "fedcba9876543210", "count": 3, "done": 2,
             "items": [["id": "n1", "status": "done"], ["id": "n2", "status": "refused", "code": "conflict"], ["id": "n4", "status": "done"]]],
            domain: .notes)
        XCTAssertEqual(partial.text, "2 of 3 notes changed. 1 could not be changed and are as they were. You can undo the rest.")
        XCTAssertEqual(partial.failedIDs, ["n2"])
        XCTAssertEqual(partial.bulkID, "fedcba9876543210")
        let stale = BulkChange.summary(["status": "refused", "code": "preview_stale", "bulk_id": NSNull(), "count": 0, "done": 0, "items": []], domain: .notes)
        XCTAssertEqual(stale.text, "Some of these changed since you looked. Nothing was changed. Look again before you confirm.")
        XCTAssertNil(stale.bulkID)
        XCTAssertFalse(stale.text.contains("preview_stale"))
        let done = BulkChange.summary(["status": "done", "code": "", "bulk_id": "fedcba9876543210", "count": 1, "done": 1, "items": [["id": "c1", "status": "done"]]], domain: .calendar)
        XCTAssertEqual(done.text, "Done: 1 event changed. You can undo this.")
    }

    func testUndoSaysWhatCameBackAndWhatWasLeftAsItIsNow() {
        let back = BulkChange.undoSummary(["status": "done", "items": [["id": "n4", "status": "undone"], ["id": "n2", "status": "already_undone"]]], domain: .notes)
        XCTAssertEqual(back, "Undone: 2 notes are back as they were.")
        let some = BulkChange.undoSummary(["status": "partial", "items": [["id": "n2", "status": "failed", "code": "undo_failed"], ["id": "n1", "status": "undone"]]], domain: .notes)
        XCTAssertEqual(some, "1 are back as they were. 1 changed again since, so Atlas left them as they are now.")
        XCTAssertEqual(BulkChange.undoSummary(["status": "refused", "code": "already_undone", "items": []], domain: .notes), "This was already undone.")
    }
}

extension BulkChangeTests {
    func testReadOnlyRecoveryRequiresTheExactReviewedSetAndReportsOnlyConfirmedItems() throws {
        let p = try XCTUnwrap(BulkPreview.from(preview()))
        let receipt: [String: Any] = ["status": "recorded", "bulk_id": p.previewID, "confirmed_ids": ["n1"], "undo_available": true]
        let result = try XCTUnwrap(BulkChange.recovered(receipt, preview: p))
        XCTAssertEqual(result.bulkID, p.previewID)
        XCTAssertTrue(result.text.contains("1 of 2 changes"))
        XCTAssertNil(BulkChange.recovered(receipt.merging(["confirmed_ids": ["unexpected"]]) { _, new in new }, preview: p))
        XCTAssertNil(BulkChange.recovered(receipt.merging(["confirmed_ids": ["n1", "n1"]]) { _, new in new }, preview: p))
        XCTAssertNil(BulkChange.recovered(receipt.merging(["status": "unknown"]) { _, new in new }, preview: p))
    }
}
