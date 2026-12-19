import XCTest
@testable import AtlasKit

final class UndoJournalTests: XCTestCase {
    func testOnlyConfirmedReversibleLocalRecordActionsExposeAnUndoButton() throws {
        let local: [String: Any] = ["action": "travel.edit", "status": "done", "undo": "available",
           "at": "2026-12-14T19:00:00+00:00", "action_id": "1234567890abcdef", "idempotency_key": "do-not-display"]
        let remote = local.merging(["action": "travel.book", "idempotency_key": "remote-record"]) { _, new in new }
        let unknown = local.merging(["status": "outcome_unknown", "idempotency_key": "unknown-record"]) { _, new in new }
        let rows = try UndoJournalEntry.decode(["receipts": [local, remote, unknown]])
        XCTAssertEqual(rows.map(\.undoActionID), ["1234567890abcdef", nil, nil])
        XCTAssertFalse(rows[0].name.contains("do-not-display"))
        XCTAssertTrue(rows[2].detail.contains("couldn’t confirm"))
        XCTAssertEqual(rows.map(\.needsOutcomeCheck), [false, false, true])
        let unknownUndo = local.merging(["undo": "new-unknown-code"]) { _, rhs in rhs }
        XCTAssertThrowsError(try UndoJournalEntry.decode(["receipts": [unknownUndo]]))
    }
}

extension UndoJournalTests {
    func testOnlyNamedReversibleConnectorActionsExposeASeparateCompensation() throws {
        let home: [String: Any] = ["action": "home.control_device", "status": "done", "undo": "available",
                                   "action_id": "1234567890abcdef", "idempotency_key": "home"]
        let travel = home.merging(["action": "travel.book", "undo": "not_reversible", "idempotency_key": "travel"]) { _, rhs in rhs }
        let relink = home.merging(["undo": "unavailable", "idempotency_key": "relink"]) { _, rhs in rhs }
        let rows = try UndoJournalEntry.decode(["receipts": [home, travel, relink]])
        XCTAssertTrue(rows[0].externalUndo)
        XCTAssertEqual(rows.map(\.undoActionID), ["1234567890abcdef", nil, nil])
        XCTAssertTrue(rows[1].detail.contains("can’t be undone"))
        XCTAssertTrue(rows[2].detail.contains("different connection"))
    }
}

extension UndoJournalTests {
    func testWorkflowReceiptsShowDistinctStepsAndRefuseMalformedReservedKeys() throws {
        let key = "@workflow:" + String(repeating: "a", count: 64) + ":"
        let note: [String: Any] = ["action": "notes.create", "status": "done", "undo": "available",
                                   "action_id": "1234567890abcdef", "idempotency_key": key + "1"]
        let event = note.merging(["action": "calendar.create", "idempotency_key": key + "0"]) { _, rhs in rhs }
        let rows = try UndoJournalEntry.decode(["receipts": [note, event]])
        XCTAssertEqual(rows.map(\.receiptReference), ["aaaaaaaa · step 2", "aaaaaaaa · step 1"])
        XCTAssertEqual(rows.map(\.undoActionID), ["1234567890abcdef", "1234567890abcdef"])
        let malformed = note.merging(["idempotency_key": key + "16"]) { _, rhs in rhs }
        XCTAssertThrowsError(try UndoJournalEntry.decode(["receipts": [malformed]]))
    }
    func testReceiptCanShowTheConsumedOwnerApprovalWithoutTheApprovedPayload() throws {
        let row: [String: Any] = ["action": "calendar.send_invitation", "idempotency_key": "recorded-attempt",
                                 "status": "outcome_unknown", "undo": "unavailable",
                                 "approval": ["reference": "1029384756abcdef", "category": 1]]
        let entry = try XCTUnwrap(UndoJournalEntry.decode(["receipts": [row]]).first)
        XCTAssertEqual(entry.approvalReference, "1029384756ab")
        XCTAssertTrue(entry.needsOutcomeCheck)
        XCTAssertNil(entry.undoActionID)
    }
}
