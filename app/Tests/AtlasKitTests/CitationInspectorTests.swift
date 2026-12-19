import XCTest
@testable import AtlasKit

/// UC-007 at the app-model level: the citation inspector says where a cited passage is, which version of its source it is and what code checked, in plain words, for every
/// source type, and says plainly when it cannot show the passage. UC-L07: the offline error reads as being offline, not as a failure of Atlas. Synthetic data only.
@MainActor
final class CitationInspectorTests: XCTestCase {
    final class ScriptedCore: CitationClient {
        var reply: [String: Any] = [:]
        var error: Error?
        var asked: [(String, Int)] = []
        func citation(_ taskID: String, index: Int) throws -> [String: Any] {
            asked.append((taskID, index))
            if let error { throw error }
            return reply
        }
    }

    static let versionHash = String(repeating: "ab", count: 32)

    static func passage(type: String, location: [String: Any], version: [String: Any], checked: Bool = true, unproven: [Double] = []) -> [String: Any] {
        [
            "citation_index": 0, "text": "The total due is 1250.50 euro.",
            "evidence": ["source_id": "doc00001", "source_type": type, "version_sha256": versionHash, "locator": ["kind": "span_only"], "span": ["start": 0, "end": 5]],
            "location": location, "version": version,
            "why": [
                "verification": unproven.isEmpty ? "verified" : "partially_verified", "checked": checked,
                "supports": [["citation": 0, "source_type": type, "checked": checked, "figures": (checked ? ["1250.50"] : []) as [String], "dates": [String]()],
                             ["citation": 1, "source_type": "mail", "checked": true, "figures": [], "dates": []]],
                "cited_sources": 2, "unproven_figures": unproven, "unproven_dates": [], "summary": "This passage is from page 2 in your documents.",
            ],
        ]
    }

    func testAPdfPageIsShownWithItsVersionAndWhatCodeChecked() async throws {
        let core = ScriptedCore()
        core.reply = Self.passage(type: "documents", location: ["kind": "page", "page": 2], version: ["version_sha256": Self.versionHash, "dated_kind": "file_modified", "dated": "2025-11-20T12:00:00+00:00"])
        guard case .loaded(let shown) = await CitationInspector.load(client: core, taskID: "task-1", index: 0) else { return XCTFail("the inspection loads") }
        XCTAssertEqual(shown.source, "Documents")
        XCTAssertEqual(shown.place, "Page 2")
        XCTAssertEqual(shown.version, "The file as it was on 20 November 2025, 12:00 UTC.")
        XCTAssertEqual(shown.fingerprint, "Version abababababab")
        XCTAssertEqual(shown.checks, [
            "Atlas checked by code that this passage is unchanged and exactly where the answer says.",
            "It states 1250.50 from the answer.",
            "The answer cites 2 passages from 2 sources.",
            "Every figure and date in the answer was found in a cited passage.",
        ])
        XCTAssertEqual(shown.summary, "This passage is from page 2 in your documents.")
        XCTAssertEqual(core.asked.count, 1)
    }

    func testOnlyTheExactCheckedCitedSourceCanBeDisplayed() async throws {
        let version = ["version_sha256": Self.versionHash, "dated_kind": "unknown"]
        let correct = Self.passage(type: "documents", location: ["kind": "page", "page": 2], version: version)
        let answer = AnswerView(["citations": [["evidence": correct["evidence"]!, "quote": "1250.50"]]])
        let citation = try XCTUnwrap(answer.citations.first)
        let core = ScriptedCore()
        core.reply = correct
        guard case .loaded = await CitationInspector.load(client: core, taskID: "t", index: 0, expecting: citation) else {
            return XCTFail("matching evidence should open")
        }
        core.reply["evidence"] = (correct["evidence"] as! [String: Any]).merging(["source_id": "an-unrelated-file"]) { _, next in next }
        guard case .failed = await CitationInspector.load(client: core, taskID: "t", index: 0, expecting: citation) else {
            return XCTFail("another source must not open even if it contains the same figure")
        }
        core.reply = Self.passage(type: "documents", location: ["kind": "page", "page": 2], version: version, checked: false)
        guard case .unavailable = await CitationInspector.load(client: core, taskID: "t", index: 0, expecting: citation) else {
            return XCTFail("unchecked text must not open")
        }
        core.reply = correct
        core.reply["citation_index"] = 1
        guard case .unavailable = await CitationInspector.load(client: core, taskID: "t", index: 0, expecting: citation) else {
            return XCTFail("another citation index must not open")
        }
    }

    func testEverySourceTypeSaysWhereThePassageIsInPlainWords() {
        XCTAssertEqual(CitationInspector.place(["kind": "paragraph", "paragraph": 3]), "Paragraph 3")
        XCTAssertEqual(CitationInspector.place(["kind": "section", "section": 1]), "Section 1")
        XCTAssertEqual(CitationInspector.place(["kind": "message_text"]), "Message text")
        XCTAssertEqual(CitationInspector.place(["kind": "message_details"]), "Message details (sender, date, subject)")
        XCTAssertEqual(CitationInspector.place(["kind": "record_fields", "fields": ["title", "amount", "period_start"]]), "The record's title, amount and period start")
        XCTAssertEqual(CitationInspector.place(["kind": "sheet_cell", "sheet": 1, "cell": "B4"]), "Sheet 1, cell B4")
        XCTAssertEqual(CitationInspector.place(["kind": "something_new"]), "In the source")
        XCTAssertEqual(CitationInspector.version(["version_sha256": Self.versionHash, "dated_kind": "record_date", "dated": "2026-10-15T00:00:00+00:00"]), "The record dated 15 October 2026, 00:00 UTC.")
        XCTAssertEqual(CitationInspector.version(["version_sha256": Self.versionHash, "dated_kind": "unknown"]), "Atlas does not know when this version was made.")
    }

    func testAPassageCodeCouldNotCheckAndUnprovenFiguresAreSaidPlainly() {
        let raw = Self.passage(type: "mail", location: ["kind": "message_text"], version: ["version_sha256": Self.versionHash, "dated_kind": "message_date", "dated": "2026-03-14T09:30:00+00:00"], checked: false, unproven: [777.77])
        let shown = CitationInspector.from(raw)
        XCTAssertEqual(shown?.checks.first, "Atlas could not check this passage against its source again. Do not rely on it.")
        XCTAssertEqual(shown?.checks.last, "Some figures or dates in the answer were not found in any cited passage.")
        XCTAssertEqual(shown?.version, "The message dated 14 March 2026, 09:30 UTC.")
        for code in ["message_text", "message_date", "partially_verified", Self.versionHash] { XCTAssertFalse((shown?.checks ?? []).joined().contains(code), code) }
    }

    func testUnavailableSupportingPassageDoesNotReadAsFullyRechecked() {
        var raw = Self.passage(type: "documents", location: ["kind": "page", "page": 2], version: ["version_sha256": Self.versionHash, "dated_kind": "unknown"])
        var why = raw["why"] as! [String: Any]
        var supports = why["supports"] as! [[String: Any]]
        supports[1]["checked"] = false
        why["supports"] = supports
        raw["why"] = why

        let checks = CitationInspector.from(raw)?.checks ?? []
        XCTAssertTrue(checks.last?.contains("could not recheck every cited passage") ?? false)
        XCTAssertFalse(checks.joined().contains("Every figure and date"))
    }

    func testAnIncompleteReplyAndEachRefusalAreSaidPlainly() async {
        let core = ScriptedCore()
        core.reply = ["citation_index": 0, "text": "x"]  // an older Core: no location, version or why
        guard case .unavailable(.unknownState) = await CitationInspector.load(client: core, taskID: "t", index: 0) else { return XCTFail("nothing half-understood is shown") }
        core.error = AtlasError.core(code: "conflict")
        guard case .failed(let changed) = await CitationInspector.load(client: core, taskID: "t", index: 0) else { return XCTFail("a changed source is a failure") }
        XCTAssertTrue(changed.contains("has changed since the answer was written"))
        core.error = AtlasError.core(code: "source_denied")
        guard case .denied(let denied) = await CitationInspector.load(client: core, taskID: "t", index: 0) else { return XCTFail("a withdrawn source is denied") }
        XCTAssertTrue(denied.contains("no longer allowed"))
        core.error = AtlasError.local("down")
        guard case .unavailable(.coreUnreachable) = await CitationInspector.load(client: core, taskID: "t", index: 0) else { return XCTFail("the Core could not be reached") }
    }

    func testBeingOfflineIsSaidAsOfflineAndThatLocalAnswersStillWork() {
        let message = AtlasError.core(code: "network_unavailable").message
        XCTAssertTrue(message.contains("cannot reach the Internet"))
        XCTAssertTrue(message.contains("Answers from your own files and mail still work"))
        XCTAssertNotEqual(message, Catalogue.shared.error("internal_error"))
    }
}

extension CitationInspectorTests {
    func testFocusReturnsOnlyToTheSameStillVisibleEvidence() throws {
        let version = ["version_sha256": Self.versionHash, "dated_kind": "unknown"]
        let original = Self.passage(type: "documents", location: ["kind": "page", "page": 2], version: version)
        let answer = AnswerView(["citations": [["evidence": original["evidence"]!, "quote": "1250.50"]]])
        let citation = try XCTUnwrap(answer.citations.first)
        let turn = UUID()
        let anchor = CitationFocusAnchor(turn: turn, citation: citation)
        XCTAssertEqual(anchor.survivingTarget(in: answer), .citation(turn: turn, index: 0))
        XCTAssertNil(anchor.survivingTarget(in: nil))
        var changed = try XCTUnwrap(original["evidence"] as? [String: Any])
        changed["version_sha256"] = String(repeating: "cd", count: 32)
        let revised = AnswerView(["citations": [["evidence": changed, "quote": "1250.50"]]])
        XCTAssertNil(anchor.survivingTarget(in: revised), "Another file version still using citation index zero is not the same source.")
        XCTAssertNil(CitationFocusAnchor(turn: turn, citation: citation, conflict: (0, 0)).survivingTarget(in: answer))
    }
}
