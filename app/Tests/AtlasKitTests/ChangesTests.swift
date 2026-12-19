import XCTest
@testable import AtlasKit

final class ChangesTests: XCTestCase {
    private let summary: [String: Any] = [
        "state": "changes", "since": "2026-11-01T09:00:00+00:00", "as_of": "2026-11-02T09:00:00+00:00", "through_seq": 7,
        "sources_digest": String(repeating: "a", count: 64), "counts": ["added": 2, "edited": 1, "removed": 1],
        "records": [
            ["id": "n4", "domain": "notes", "change": "added", "title": "Garden", "at": "2026-11-02T08:00:00+00:00"],
            ["id": "n3", "domain": "notes", "change": "removed", "title": "Old list", "at": "2026-11-02T07:00:00+00:00"],
        ],
        "sources": [
            ["source_id": "doc-a", "source_type": "documents", "change": "edited", "dated": "2026-11-01T08:00:00+00:00"],
            ["source_id": "msg-2", "source_type": "mail", "change": "added"],
        ],
        "not_checked": ["finance"], "truncated": false,
    ]

    func testChangesAreSaidInPlainWordsWithCountsAndTitlesAndNoCodesOrIds() throws {
        let changes = try XCTUnwrap(ChangeSummary(summary))
        XCTAssertEqual(changes.headline, "Since you last looked: 2 new, 1 changed, 1 removed.")
        XCTAssertEqual(changes.lines, ["New note: “Garden”", "Removed note: “Old list”", "Changed document (source dated 2026-11-01)", "New email", "Not checked now: items."])
        for line in [changes.headline] + changes.lines {
            for code in ["added", "edited", "doc-a", "msg-2", "n4", "finance", "no_baseline"] { XCTAssertFalse(line.contains(code), line) }
        }
    }

    func testMarkingSeenSendsExactlyTheSummaryThatWasShown() throws {
        let changes = try XCTUnwrap(ChangeSummary(summary))
        XCTAssertEqual(changes.seenRequest["through_seq"] as? Int, 7)
        XCTAssertEqual(changes.seenRequest["sources_digest"] as? String, String(repeating: "a", count: 64))
    }

    func testOnlyTheFinalChangePageCanBeAcknowledged() throws {
        var partial = summary
        partial["truncated"] = true
        let continuation = try XCTUnwrap(ChangePage(["summary": partial, "next_page": "next", "seen_receipt": NSNull()]))
        XCTAssertEqual(continuation.nextPage, "next")
        XCTAssertFalse(continuation.canAcknowledge)
        XCTAssertNil(ChangePage(["summary": partial, "next_page": "next", "seen_receipt": "premature"]))
        let last = try XCTUnwrap(ChangePage(["summary": summary, "next_page": NSNull(), "seen_receipt": "final"]))
        XCTAssertTrue(last.canAcknowledge)
        XCTAssertEqual(last.receipt, "final")
        XCTAssertNil(last.nextPage)
    }

    func testNoBaselineAndNoChangesAreSaidPlainlyAndAMalformedReplyShowsNothing() throws {
        var first = summary
        first["state"] = "no_baseline"
        XCTAssertTrue(try XCTUnwrap(ChangeSummary(first)).headline.hasPrefix("Atlas has nothing to compare with yet."))
        first["state"] = "no_changes"
        XCTAssertEqual(try XCTUnwrap(ChangeSummary(first)).headline, "No changes in what Atlas could check.")
        first["not_checked"] = []

        XCTAssertEqual(try XCTUnwrap(ChangeSummary(first)).headline, "Nothing has changed since you last looked.")
        var broken = summary
        broken.removeValue(forKey: "counts")
        XCTAssertNil(ChangeSummary(broken))
    }

    func testConflictingSourcesShowEveryFigureWithItsSourceAndDateAndPreferNone() {
        let envelope: [String: Any] = ["conflicts": [["figures": [
            ["citation": 0, "value": 900.0, "source_id": "quotea01", "source_type": "documents", "dated": "2026-01-05T09:00:00+00:00"],
            ["citation": 1, "value": 950.0, "source_id": "quoteb01", "source_type": "documents"],
        ]]]]
        XCTAssertEqual(SourceConflicts.lines(envelope), [
            "Your sources disagree. Atlas shows each figure and does not choose between them.",
            "900.00 in source 1 (a document, dated 2026-01-05)",
            "950.00 in source 2 (a document)",
        ])
        XCTAssertEqual(SourceConflicts.lines(["answer": "x"]), [])
    }
}
