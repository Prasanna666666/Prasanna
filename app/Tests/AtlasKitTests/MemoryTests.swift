import XCTest
@testable import AtlasKit

final class MemoryTests: XCTestCase {
    private final class ScriptedCore: MemoryClient {
        var reply: [String: Any] = [:]
        var correction: (String, Int, String)?
        var expiry: (String, Int, String?)?
        var deletion: [String] = []

        func remember(_ text: String, options: [String: Any]) throws -> [String: Any] { reply }
        func searchMemory(_ query: String, sourceId: String?) throws -> [String: Any] { reply }
        func correctMemory(_ memoryId: String, expectedVersion: Int, text: String) throws -> [String: Any] {
            correction = (memoryId, expectedVersion, text)
            return reply
        }
        func setReviewedMemoryExpiry(_ memoryId: String, expectedVersion: Int, expiresAt: String?, priorExpiry: String?) throws -> [String: Any] {
            expiry = (memoryId, expectedVersion, expiresAt)
            return reply
        }
        func deleteMemory(_ memoryIds: [String]) throws -> [String: Any] { deletion = memoryIds; return reply }
        func memoryDeletions() throws -> [String: Any] { reply }
    }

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

    @MainActor
    func testMemoryChangesUseTheDisplayedVersionAndRequireTheCoreToConfirmTheSameRecord() async throws {
        let shown = try XCTUnwrap(MemoryOutcome.item(record()))
        let core = ScriptedCore()
        core.reply = record(["version": shown.version + 1])
        let correction = try await MemoryRunner.apply(client: core, change: .correct(shown, "Synthetic correction"))
        XCTAssertEqual(correction, "Atlas saved your correction.")
        XCTAssertEqual(core.correction?.0, shown.memoryId)
        XCTAssertEqual(core.correction?.1, shown.version)
        XCTAssertEqual(core.correction?.2, "Synthetic correction")

        core.reply = record()
        _ = try await MemoryRunner.apply(client: core, change: .expiry(shown, nil))
        XCTAssertEqual(core.expiry?.0, shown.memoryId)
        XCTAssertEqual(core.expiry?.1, shown.version)
        XCTAssertNil(core.expiry?.2)

        core.reply = ["deleted": ["mem-0000000000000000"], "not_found": [String]()]
        do {
            _ = try await MemoryRunner.apply(client: core, change: .delete(shown))
            XCTFail("A receipt for a different record must never confirm this deletion")
        } catch AtlasError.core(let code) {
            XCTAssertEqual(code, "internal_error")
        }
        core.reply = ["deleted": [shown.memoryId], "not_found": [String]()]
        let deleted = try await MemoryRunner.apply(client: core, change: .delete(shown))
        XCTAssertEqual(deleted, "Deleted 1 memory and every earlier version.")
        XCTAssertEqual(core.deletion, [shown.memoryId])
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

    func testEarlierMemoryVersionReopensOnlyItsExactEvidence() throws {
        let version = String(repeating: "a", count: 64)
        let evidence: [String: Any] = [
            "source_id": "doc-0001", "source_type": "documents", "version_sha256": version,
            "locator": ["kind": "page", "page": 2], "span": ["start": 80, "end": 92]
        ]
        let provenance: [String: Any] = ["kind": "source", "location": "page 2", "evidence": evidence]
        let earlier: [String: Any] = ["version": 1, "text": "old synthetic fact", "provenance": provenance]
        let item = try XCTUnwrap(MemoryOutcome.item(record(["history": [earlier]])))
        let expected = try XCTUnwrap(item.sourceVersions[1])
        XCTAssertNil(item.sourceVersions[2])
        XCTAssertTrue(item.historyLines[0].contains("You linked this to page 2"))
        let response: [String: Any] = [
            "evidence": evidence, "location": ["kind": "page", "page": 2], "text": "Exact text.", "truncated": false,
        ]
        XCTAssertEqual(MemorySourceSnippet(response, expecting: expected)?.text, "Exact text.")
        var replaced = response
        var wrong = evidence
        wrong["span"] = ["start": 81, "end": 92]
        replaced["evidence"] = wrong
        XCTAssertNil(MemorySourceSnippet(replaced, expecting: expected))
    }

    func testExpiryEmptyTruncatedAndMalformedListsAreSaidPlainly() {
        guard case .loaded(let items) = MemoryOutcome.listing(["items": [record(["expires_at": "2026-12-31T00:00:00+00:00"])], "truncated": false], at: .distantPast) else { return XCTFail() }
        XCTAssertEqual(items[0].expiryLine, "Atlas forgets this on 2026-12-31.")
        guard case .empty = MemoryOutcome.listing(["items": [], "truncated": false]) else { return XCTFail() }
        guard case .partial(_, let note) = MemoryOutcome.listing(["items": [record()], "truncated": true]) else { return XCTFail() }
        XCTAssertTrue(note.hasPrefix("More memories match"))
        guard case .unavailable(.unknownState) = MemoryOutcome.listing([:]) else { return XCTFail() }
        guard case .unavailable(.unknownState) = MemoryOutcome.listing(["items": [["text": "no id"]]]) else { return XCTFail() }  // half a memory is never shown
    }

    func testLateAndInvalidExpiryCannotDisplayAStoredValue() {
        let due = Date(timeIntervalSince1970: 1_767_225_600)
        let stale = record(["expires_at": "2026-01-01T01:00:00+01:00"])
        let fresh = record(["memory_id": "mem-0123456789abcdee"])
        guard case .loaded(let items) = MemoryOutcome.listing(["items": [stale, fresh]], at: due) else { return XCTFail() }
        XCTAssertEqual(items.map(\.memoryId), ["mem-0123456789abcdee"])
        guard case .empty = MemoryOutcome.listing(["items": [stale]], at: due) else { return XCTFail() }
        guard case .unavailable(.unknownState) = MemoryOutcome.listing(["items": [record(["expires_at": "invalid"])]], at: due)
        else { return XCTFail() }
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
        XCTAssertTrue(MemoryOutcome.errorMessage(AtlasError.core(code: "conflict")).contains("Review it again before saving"))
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
