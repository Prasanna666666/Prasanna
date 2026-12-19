import Foundation
import XCTest
@testable import AtlasKit

final class LegacyInventoryTests: XCTestCase {
    private let report = #"{"legacy_kind":"finance","known_tables":{"transactions":4,"documents":2},"tables_with_partial_or_full_mapping":["transactions"],"other_table_count":2,"migration_performed":false}"#

    func testCaseOriginalsRequireWholeMembershipAndTheExpectedCaseNumber() throws {
        let digest = String(repeating: "a", count: 64)
        let json = #"{"case_id":7,"required_count":2,"ready":true,"selected_count":2,"matched_count":2,"recovery_performed":false,"review_sha256":""# + digest + #"","items":[{"position":1,"status":"matched_original"},{"position":2,"status":"matched_original"}]}"#
        let ok = try XCTUnwrap(LegacyRecoveryCheck.parse(status: 0, data: Data(json.utf8), selected: 2, expectedCase: 7))
        XCTAssertEqual(ok.requiredCount, 2)
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 0, data: Data(json.utf8), selected: 2, expectedCase: 8))
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 0, data: Data(json.utf8), selected: 2))
        let missing = json.replacingOccurrences(of: #""required_count":2"#, with: #""required_count":3"#)
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 0, data: Data(missing.utf8), selected: 2, expectedCase: 7))
    }

    func testCountsAreNotAnImportResult() throws {
        let result = LegacyInventoryOutcome.parse(status: 0, data: Data(report.utf8))
        guard case .inspected(let value) = result else { return XCTFail("Expected an inventory") }
        XCTAssertEqual(value.kind, .finance)
        XCTAssertEqual(value.knownTables["transactions"], 4)
        XCTAssertEqual(value.mappedTables, ["transactions"])
        XCTAssertTrue(result.message.contains("Nothing was imported"))
    }

    func testDeclinesMalformedOrContradictoryOutput() {
        for text in [report.replacingOccurrences(of: "false", with: "true"),
                     report.replacingOccurrences(of: "transactions\":4", with: "transactions\":-4"),
                     report.replacingOccurrences(of: "[\"transactions\"]", with: "[\"unknown\"]"),
                     "{}"] {
            XCTAssertEqual(LegacyInventoryOutcome.parse(status: 0, data: Data(text.utf8)), .unavailable)
        }
        XCTAssertEqual(LegacyInventoryOutcome.parse(status: 1, data: Data(report.utf8)), .unavailable)
        XCTAssertEqual(LegacyInventoryOutcome.parse(status: 1, data: Data("inspect-legacy-migration: refused wrong_key\n".utf8)), .wrongKey)
        XCTAssertEqual(LegacyInventoryOutcome.parse(status: 1, data: Data("inspect-legacy-migration: refused source_has_pending_journal\n".utf8)), .pendingJournal)
    }

    func testFinancePreviewMustMatchExactExportAndNeverClaimAnImport() throws {
        let digest = String(repeating: "a", count: 64)
        let payload = """
        {"database_sha256":"\(digest)","mapped_rows":2,"unmappable_rows":0,"source_only_rows":1,"mapping_reconciled":true,"migration_performed":false}
        """
        let preview = try XCTUnwrap(LegacyFinancePreview.parse(status: 0, data: Data(payload.utf8), expecting: digest))
        XCTAssertEqual(preview.sourceOnlyRows, 1)
        XCTAssertTrue(preview.confirmsImport(status: 0, data: Data("import-finance: ok 2 records; 1 other legacy rows kept only in the original\n".utf8)))
        XCTAssertFalse(preview.confirmsImport(status: 0, data: Data("import-finance: ok 20 records\n".utf8)))
        XCTAssertFalse(preview.confirmsImport(status: 1, data: Data("import-finance: ok 2 records\n".utf8)))
        let changed = Data("import-finance: refused original_changed\n".utf8)
        XCTAssertEqual(LegacyFinanceImportOutcome.parse(status: 1, data: changed, preview: preview), .changedExport)
        let invalid = Data("import-finance-vault: refused vault_authentication_failed\n".utf8)
        XCTAssertEqual(LegacyFinanceImportOutcome.parse(status: 1, data: invalid, preview: preview), .wrongSecret)
        let unrelated = Data("import-finance: refused private command output\n".utf8)
        let unknown = LegacyFinanceImportOutcome.parse(status: 1, data: unrelated, preview: preview)
        XCTAssertEqual(unknown, .unavailable)
        XCTAssertFalse(unknown.message.contains("private command output"))
        XCTAssertNil(LegacyFinancePreview.parse(status: 0, data: Data(payload.utf8), expecting: String(repeating: "b", count: 64)))
        for spelling in ["\"unmappable_rows\":1", "\"migration_performed\":true"] {
            let key = String(spelling.split(separator: ":")[0])
            let original = spelling.hasSuffix(":1") ? key + ":0" : key + ":false"
            let different = payload.replacingOccurrences(of: original, with: spelling)
            XCTAssertNil(LegacyFinancePreview.parse(status: 0, data: Data(different.utf8), expecting: digest))
        }
    }
}

extension LegacyInventoryTests {
    func testRecoveryReportDoesNotAllowASaveWhenOneFileIsUnmatched() throws {
        let json = #"{"recovery_performed":false,"selected_count":2,"matched_count":1,"ready":false,"items":[{"position":1,"status":"matched_original"},{"position":2,"status":"no_exact_match"}]}"#
        let report = try XCTUnwrap(LegacyRecoveryCheck.parse(status: 1, data: Data(json.utf8), selected: 2))
        XCTAssertFalse(report.ready)
        XCTAssertEqual(report.items.map(\.message), ["Exact match", "No exact match"])
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 0, data: Data(json.utf8), selected: 2))
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 1, data: Data(json.utf8), selected: 1))
        let dishonest = json.replacingOccurrences(of: "\"ready\":false", with: "\"ready\":true")
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 0, data: Data(dishonest.utf8), selected: 2))
        let reordered = json.replacingOccurrences(of: "\"position\":2", with: "\"position\":1")
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 1, data: Data(reordered.utf8), selected: 2))
    }
}

extension LegacyInventoryTests {
    func testReadyRecoveryMustCarryTheExactReviewFingerprint() throws {
        let digest = String(repeating: "a", count: 64)
        let stem = #"{"recovery_performed":false,"selected_count":1,"matched_count":1,"ready":true,"items":[{"position":1,"status":"matched_original"}]"#
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 0, data: Data((stem + "}").utf8), selected: 1))
        let ready = stem + ",\"review_sha256\":\"\(digest)\"}"
        XCTAssertEqual(LegacyRecoveryCheck.parse(status: 0, data: Data(ready.utf8), selected: 1)?.reviewDigest, digest)
        let wrong = ready.replacingOccurrences(of: digest, with: digest.uppercased())
        XCTAssertNil(LegacyRecoveryCheck.parse(status: 0, data: Data(wrong.utf8), selected: 1))
    }
    func testOnePrivateLegacyFinanceNoteMatchesTheExactRequest() throws {
        let digest = String(repeating: "a", count: 64)
        let text = "Private example € 19.50\nAnother line"
        func data(_ id: Int, _ body: String, _ hash: String) throws -> Data {
            try JSONSerialization.data(withJSONObject: ["id": id, "body": body, "database_sha256": hash])
        }
        let wire = try data(7, text, digest)
        XCTAssertEqual(LegacyFinanceNote.parse(status: 0, data: wire, id: 7, digest: digest)?.body, text)
        XCTAssertNil(LegacyFinanceNote.parse(status: 0, data: wire, id: 8, digest: digest))
        XCTAssertNil(LegacyFinanceNote.parse(status: 0, data: wire, id: 7, digest: String(repeating: "b", count: 64)))
        let oversized = try data(7, String(repeating: "é", count: 9_000), digest)
        XCTAssertNil(LegacyFinanceNote.parse(status: 0, data: oversized, id: 7, digest: digest))
    }


    func testArchivedCaseSummaryNeverSubstitutesForFinanceNoteWithSameId() throws {
        let digest = String(repeating: "a", count: 64)
        let object: [String: Any] = [
            "id": 7, "body": "Unverified words from the old app",
            "database_sha256": digest, "archive_excerpt": "library_case",
        ]
        let data = try JSONSerialization.data(withJSONObject: object)
        XCTAssertNil(LegacyFinanceNote.parse(status: 0, data: data, id: 7, digest: digest))
        let found = LegacyFinanceNote.parse(status: 0, data: data, id: 7, digest: digest, archiveExcerpt: "library_case")
        XCTAssertEqual(found?.body, "Unverified words from the old app")
    }


    func testArchivedFinanceTaskCopiesOnlyWithoutChangingWhatItMeans() throws {
        let digest = String(repeating: "a", count: 64)
        let columns = ["id", "title", "due", "recurrence", "done", "person_id"]
        func row(_ fields: [String?], partial: Int? = nil) throws -> LegacyVaultPage {
            let cells: [[String: Any]] = fields.enumerated().map { index, value in
                ["text": value.map { $0 as Any } ?? NSNull(), "partial": index == partial]
            }
            let raw: [String: Any] = [
                "table": "tasks", "columns": columns, "rows": [cells], "fields_not_shown": 0,
                "total": 1, "offset": 0, "database_sha256": digest, "legacy_kind": "finance",
            ]
            return try XCTUnwrap(LegacyVaultPage.parse(status: 0, data: JSONSerialization.data(withJSONObject: raw),
                                                     table: "tasks", offset: 0, digest: digest))
        }
        let source: [String?] = ["14", "Renew insurance", "2026-12-17", "none", "1", nil]
        let copied = try XCTUnwrap(LegacyTaskProject.reviewedRow(row(source), row: 0))
        XCTAssertEqual(copied.recordID, "legacy-task-" + digest + "-14")
        XCTAssertEqual(copied.draft.domain, .projects)
        XCTAssertEqual(copied.draft.title, "Renew insurance")
        XCTAssertEqual(copied.draft.dueOn, "2026-12-17")
        XCTAssertTrue(copied.draft.resolved)
        let proof: [String: Any] = ["id": 14, "database_sha256": digest, "title": "Renew insurance", "due_on": "2026-12-17", "done": true]
        XCTAssertEqual(LegacyTaskProject.verified(status: 0, data: try JSONSerialization.data(withJSONObject: proof), expecting: copied), copied)
        let changed = proof.merging(["title": "different"]) { _, incoming in incoming }
        XCTAssertNil(LegacyTaskProject.verified(status: 0, data: try JSONSerialization.data(withJSONObject: changed), expecting: copied))
        for (index, replacement) in [(2, "2026-12-17T17:00"), (2, "2026-02-29"), (3, "monthly"), (5, "17"), (4, "yes")] {
            var changed = source
            changed[index] = replacement
            XCTAssertNil(LegacyTaskProject.reviewedRow(try row(changed), row: 0))
        }
        XCTAssertNil(LegacyTaskProject.reviewedRow(try row(source, partial: 1), row: 0))
        let otherSource: [String?] = ["15", "Read the archived receipt", nil, "none", "0", nil]
        let other = try XCTUnwrap(LegacyTaskProject.reviewedRow(row(otherSource), row: 0))
        let payload = try XCTUnwrap(LegacyTaskProject.batchPayload([copied, other], now: Date(timeIntervalSince1970: 0)))
        XCTAssertEqual(Set(payload.keys), ["database_sha256", "items", "date"])
        XCTAssertNil(LegacyTaskProject.batchPayload([copied, copied], now: Date()))
        let items = try XCTUnwrap(payload["items"] as? [[String: Any]])
        XCTAssertEqual(items.map { $0["id"] as? Int }, [14, 15])
        XCTAssertEqual(items.map { $0["title"] as? String }, ["Renew insurance", "Read the archived receipt"])
        var linked = source
        linked[5] = "17"
        let selection = try XCTUnwrap(LegacyCommitmentTask.reviewedRow(row(linked), row: 0))
        let verified = proof.merging(["person_id": 17, "person": "Synthetic person"]) { _, incoming in incoming }
        let commitment = try XCTUnwrap(LegacyCommitmentTask.verified(
            status: 0, data: JSONSerialization.data(withJSONObject: verified), expecting: selection
        ))
        XCTAssertEqual(commitment.draft.domain, .commitments)
        XCTAssertEqual(commitment.draft.person, "Synthetic person")
        XCTAssertEqual(commitment.draft.dueOn, "2026-12-17")
        XCTAssertTrue(commitment.draft.resolved)
        XCTAssertTrue(commitment.draft.responseDraft.isEmpty)
        let substituted = verified.merging(["person_id": 18]) { _, incoming in incoming }
        XCTAssertNil(LegacyCommitmentTask.verified(
            status: 0, data: try JSONSerialization.data(withJSONObject: substituted), expecting: selection
        ))
        XCTAssertNil(LegacyCommitmentTask.reviewedRow(try row(linked, partial: 5), row: 0))
    }


    func testReadOnlyTaskPlanMustAccountForEveryInspectedRow() throws {
        let digest = String(repeating: "a", count: 64)
        let raw: [String: Any] = [
            "inspected": 3, "eligible": 1, "kept_in_vault": ["linked_person": 1, "due_date_or_time": 1],
            "limited": false, "migration_performed": false, "database_sha256": digest,
        ]
        func parse(_ changes: [String: Any]) throws -> LegacyTaskCopyPlan? {
            let encoded = try JSONSerialization.data(withJSONObject: raw.merging(changes) { _, value in value })
            return LegacyTaskCopyPlan.parse(status: 0, data: encoded, digest: digest)
        }
        XCTAssertEqual(try parse([:])?.stayed, 2)
        XCTAssertNil(try parse(["inspected": 2]))
        XCTAssertNil(try parse(["migration_performed": true]))
        XCTAssertNil(try parse(["kept_in_vault": ["unrecognised": 2]]))
        XCTAssertNil(try parse(["limited": true]))
    }

}
