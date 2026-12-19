import XCTest
@testable import AtlasKit

/// UC-L08 at the app-model level: a question that fails because the local model is not available shows what Atlas found (labelled as no answer
/// written), fetched from the Core's search-only route; any other failure, a Stop or an expiry never fetches it. Synthetic data only.
@MainActor
final class SearchOnlyTests: XCTestCase {
    final class ScriptedCore: QuestionClient, SearchOnlyClient {
        var states: [String]
        var reason: String?
        var found: [String: Any]
        var cancelled: [String] = []
        var answers = 0
        var submitted = 0
        var searchedIDs: [String] = []
        var reasonsAsked = 0
        var searches = 0
        var failSearch = false
        var onAsk: () -> Void = {}
        init(states: [String], reason: String?, found: [String: Any] = [:]) { self.states = states; self.reason = reason; self.found = found }

        func ask(question: String, scope: [String]) throws -> String { submitted += 1; onAsk(); return "task-1" }
        func state(_ taskID: String) throws -> String {
            if !cancelled.isEmpty { return "cancelled" }
            return states.isEmpty ? "failed" : states.removeFirst()
        }
        func cancel(_ taskID: String) throws { cancelled.append(taskID) }
        func answer(_ taskID: String) throws -> [String: Any] { answers += 1; return [:] }
        func failureReason(_ taskID: String) throws -> String? { reasonsAsked += 1; return reason }
        func searchOnly(_ taskID: String) throws -> [String: Any] {
            searches += 1
            searchedIDs.append(taskID)
            if failSearch { throw AtlasError.core(code: "conflict") }
            return found
        }
    }

    static let foundInvoice: [String: Any] = [
        "answer_written": false, "reason": "model_unavailable", "state": "results",
        "results": [["source_id": "src-0001", "source_type": "documents", "title": "Invoice 2026-031", "excerpt": "Total due: 1250.50 EUR", "locator_kind": "page", "locator": ["kind": "page", "page": 2]]],
        "coverage": [["source_type": "documents", "total": 3, "searched": 3, "complete": true]],
    ]

    func testAModelUnavailableFailureShowsWhatAtlasFoundLabelledAsNoAnswerWritten() async throws {
        let core = ScriptedCore(states: ["running", "failed"], reason: "model_unavailable", found: Self.foundInvoice)
        let result = try await QuestionRunner.runWithFallback(client: core, question: "What is the total due?", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000)
        guard case .ended(.failed) = result.outcome else { return XCTFail("the task still failed: no answer was written") }
        let found = try XCTUnwrap(result.found)
        XCTAssertEqual(found.passages, [FoundPassage(sourceID: "src-0001", sourceType: "documents", source: "Documents", title: "Invoice 2026-031", excerpt: "Total due: 1250.50 EUR", place: "Page 2")])
        XCTAssertNil(found.notice)
        XCTAssertTrue(SearchOnlyView.heading.contains("No answer was written"))
        XCTAssertEqual(core.answers, 0)  // the answer route is never asked for a failed task
        XCTAssertEqual(core.searches, 1)
    }

    func testARecoveredQuestionCanStillShowLocalPassagesWithoutResubmitting() async throws {
        let core = ScriptedCore(states: ["running", "failed"], reason: "model_unavailable", found: Self.foundInvoice)
        let result = try await QuestionRunner.resumeWithFallback(client: core, id: "original-task", stop: StopSignal(), pollNanoseconds: 0)
        XCTAssertEqual(result.found?.passages.first?.place, "Page 2")
        XCTAssertEqual(core.searchedIDs, ["original-task"])
        XCTAssertEqual(core.submitted, 0)
        XCTAssertEqual(core.answers, 0)
    }

    func testReopenedInterruptedQuestionShowsTheActualReasonAndNeverRefetchesAnAnswer() async {
        let core = ScriptedCore(states: [], reason: "needs_attention")
        let result = await QuestionRunner.reopenFailure(client: core, id: "original-task")
        XCTAssertEqual(result.ending?.kind, .failed(.interrupted))
        XCTAssertNil(result.found)
        XCTAssertEqual(core.answers + core.submitted + core.searches, 0)
    }

    func testAVisibleFallbackIsWithheldWhenOneOfItsSourcesIsWithdrawn() throws {
        let found = try XCTUnwrap(SearchOnlyView.from(Self.foundInvoice))
        XCTAssertTrue(Withdrawal.hides(found, withdrawn: ["documents"]))
        XCTAssertFalse(Withdrawal.hides(found, withdrawn: ["mail"]))
        XCTAssertFalse(Withdrawal.hides(found, withdrawn: []))
    }

    func testAnyOtherFailureNeverFetchesTheSearchOnlyResults() async throws {
        let core = ScriptedCore(states: ["running", "failed"], reason: "citation_failed", found: Self.foundInvoice)
        let result = try await QuestionRunner.runWithFallback(client: core, question: "q", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000)
        XCTAssertNil(result.found)
        XCTAssertEqual(core.reasonsAsked, 1)
        XCTAssertEqual(core.searches, 0)
    }

    func testStopStillShowsCancelledAndFetchesNothing() async throws {
        let core = ScriptedCore(states: ["queued", "running", "running"], reason: "model_unavailable", found: Self.foundInvoice)
        let stop = StopSignal()
        core.onAsk = { XCTAssertNil(stop.request()) }  // Stop pressed before the ID returned
        let result = try await QuestionRunner.runWithFallback(client: core, question: "q", scope: ["documents"], stop: stop, pollNanoseconds: 1_000)
        guard case .ended(.cancelled) = result.outcome else { return XCTFail("Stop shows Cancelled, never Failed") }
        XCTAssertEqual(core.cancelled, ["task-1"])
        XCTAssertNil(result.found)
        XCTAssertEqual(core.reasonsAsked + core.searches + core.answers, 0)
    }

    func testAnExpiredTaskFetchesNothing() async throws {
        let core = ScriptedCore(states: ["running", "expired"], reason: "model_unavailable", found: Self.foundInvoice)
        let result = try await QuestionRunner.runWithFallback(client: core, question: "q", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000)
        guard case .ended(.expired) = result.outcome else { return XCTFail("expired stays expired") }
        XCTAssertNil(result.found)
        XCTAssertEqual(core.reasonsAsked + core.searches, 0)
    }

    func testAFallbackThatCannotBeFetchedLeavesThePlainFailure() async throws {
        let core = ScriptedCore(states: ["failed"], reason: "model_unavailable", found: Self.foundInvoice)
        core.failSearch = true
        let result = try await QuestionRunner.runWithFallback(client: core, question: "q", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000)
        guard case .ended(.failed) = result.outcome else { return XCTFail("still failed") }
        XCTAssertNil(result.found)
    }

    func testRevokedNoMatchAndPartialSearchesSayWhatHappenedAndAnythingElseIsNeverShown() {
        let denied = SearchOnlyView.from(["answer_written": false, "reason": "model_unavailable", "state": "denied", "results": Self.foundInvoice["results"]!, "coverage": []])
        XCTAssertEqual(denied?.passages, [])  // a source turned off since: nothing from it is shown
        XCTAssertEqual(denied?.notice, "Atlas is not allowed to search these sources any more, so nothing is shown.")
        XCTAssertEqual(SearchOnlyView.from(["answer_written": false, "reason": "model_unavailable", "state": "no_results", "results": [], "coverage": []])?.notice,
                       "Atlas found nothing for this question in the sources you chose.")
        XCTAssertNotNil(SearchOnlyView.from(["answer_written": false, "reason": "model_unavailable", "state": "partial", "results": [], "coverage": []])?.notice)
        XCTAssertNil(SearchOnlyView.from(["answer_written": true, "reason": "model_unavailable", "state": "results", "results": [], "coverage": []]))
        XCTAssertNil(SearchOnlyView.from(["answer_written": false, "reason": "something_else", "state": "results", "results": [], "coverage": []]))
        XCTAssertNil(SearchOnlyView.from(["answer_written": false, "reason": "model_unavailable", "state": "unknown_state", "results": [], "coverage": []]))
    }

    func testEveryLocatorIsShownInPlainWords() {
        XCTAssertEqual(SearchOnlyView.place(["kind": "page", "page": 3]), "Page 3")
        XCTAssertEqual(SearchOnlyView.place(["kind": "block", "block": 0]), "Section 1")
        XCTAssertEqual(SearchOnlyView.place(["kind": "message_part", "message_part": "body"]), "Message text")
        XCTAssertEqual(SearchOnlyView.place(["kind": "sheet_cell", "sheet": 0, "cell": "B7"]), "Sheet 1, cell B7")
        XCTAssertEqual(SearchOnlyView.place(["kind": "span_only"]), "In the source")
        XCTAssertEqual(SearchOnlyView.place(nil), "In the source")
    }
}

extension SearchOnlyTests {
    func testSearchFallbackExplainsProviderWindowAndRankedResultsWithoutClaimingCompleteness() throws {
        let reply: [String: Any] = [
            "answer_written": false, "reason": "model_unavailable", "state": "partial", "ranked_shortlist": true, "results": [],
            "coverage": [["source_type": "mail", "total": 10, "searched": 10, "complete": false, "coverage_limited": true]]
        ]
        let notice = try XCTUnwrap(SearchOnlyView.from(reply)?.notice)
        XCTAssertTrue(notice.contains("10 of 10 found in the accessible range"))
        XCTAssertTrue(notice.contains("did not read the full source"))
        XCTAssertTrue(notice.contains("not every match"))
    }
}
