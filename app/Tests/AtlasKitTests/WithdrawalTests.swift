import XCTest
@testable import AtlasKit

/// MAC-20, the app model's withdrawal behaviour (AppModel delegates to these): results shown from a withdrawn source are cleared, answers that
/// cite it are replaced by a notice, results that come back after the withdrawal are discarded, and incomplete coverage is worded truthfully.
final class WithdrawalTests: XCTestCase {
    func testRegrantKeepsTheSameSourceNameButStillWithdrawsOldResults() {
        let files = ["source_type": "documents", "grant_id": "files"]
        let oldMail = ["source_type": "mail", "grant_id": "mail-old"]
        let newMail = ["source_type": "mail", "grant_id": "mail-new"]
        XCTAssertEqual(Withdrawal.withdrawnSources(before: [files, oldMail], after: [files, newMail]), ["mail"])
        XCTAssertEqual(Withdrawal.withdrawnSources(before: [files, oldMail], after: [files]), ["mail"])
        XCTAssertTrue(Withdrawal.withdrawnSources(before: [files], after: [files, newMail]).isEmpty)
    }

    private func result(_ id: String, _ type: String) -> LibraryResult {
        LibraryResult(id: id, sourceType: type, kind: type, title: id, excerpt: "", place: "")
    }

    private func answer(citing types: [String], coverage: [String: Any]? = nil, notSearched: [[String: Any]] = []) -> AnswerView {
        var raw: [String: Any] = ["answer": "x", "citations": types.map { ["evidence": ["source_type": $0, "locator": ["kind": "span_only"]], "quote": "q"] }, "not_searched": notSearched]
        if let coverage { raw["coverage"] = coverage }
        return AnswerView(raw)
    }

    func testWithdrawingASourceClearsEveryShownResultFromItAndOnlyThose() {
        let page = LibraryPage(results: [result("d1", "documents"), result("m1", "mail"), result("d2", "documents")], coverageLine: "Searched 3.")
        guard case .partial(let kept, let notice) = Withdrawal.library(.loaded(page), withdrawn: ["mail"]) else { return XCTFail("scope changed") }
        XCTAssertEqual(kept.results.map(\.id), ["d1", "d2"])
        XCTAssertNil(kept.coverageLine)
        XCTAssertTrue(notice.contains("Search again"))
        guard case .partial(let removed, _) = Withdrawal.library(.loaded(page), withdrawn: ["mail", "documents"]) else { return XCTFail("not a fresh empty search") }
        XCTAssertTrue(removed.results.isEmpty)
        guard case .partial(let partly, let revised) = Withdrawal.library(.partial(page, note: "Mail: read 1 of 3."), withdrawn: ["documents"]) else { return XCTFail("partial stays partial") }
        XCTAssertEqual(partly.results.map(\.id), ["m1"])
        XCTAssertFalse(revised.contains("read 1 of 3"))
    }

    func testAnUncitedAnswerStillDependsOnTheOriginalSearchScope() {
        let uncited = answer(citing: [])
        XCTAssertFalse(Withdrawal.hides(uncited, withdrawn: ["mail"]))
        XCTAssertTrue(Withdrawal.hidesScreenResult(requested: ["documents", "mail"], withdrawn: ["mail"]))
        XCTAssertFalse(Withdrawal.hidesScreenResult(requested: ["documents"], withdrawn: ["mail"]))
        XCTAssertTrue(Withdrawal.hidesScreenResult(requested: nil, withdrawn: ["mail"]))
        XCTAssertFalse(Withdrawal.hidesScreenResult(requested: nil, withdrawn: []))
    }

    func testAnAnswerCitingAWithdrawnSourceIsTakenOffAndOneThatDoesNotStays() {
        XCTAssertTrue(Withdrawal.hides(answer(citing: ["mail", "documents"]), withdrawn: ["mail"]))
        XCTAssertFalse(Withdrawal.hides(answer(citing: ["documents"]), withdrawn: ["mail"]))
        XCTAssertFalse(Withdrawal.hides(answer(citing: ["mail"]), withdrawn: []))
    }

    func testAResultThatComesBackAfterTheWithdrawalIsDiscarded() {
        let generation = ResultGeneration()
        let before = generation.token()  // a search started
        generation.advance()  // the owner withdrew a source while it ran
        XCTAssertFalse(generation.isCurrent(before))  // its result is not shown
        XCTAssertTrue(generation.isCurrent(generation.token()))
    }

    func testIncompleteCoverageIsWordedTruthfullyAndUnsearchedSourcesAreNamed() {
        let view = answer(citing: ["documents"], coverage: ["state": "partial", "searched": 3, "total": 10], notSearched: [["source_type": "mail", "reason_code": "no_grant"]])
        XCTAssertEqual(view.coverageLine, "Searched part of what is in scope. Searched 3 of 10.")
        XCTAssertEqual(view.notSearched, ["Mail: You have not allowed Atlas to search this."])
        let indexing = answer(citing: [], coverage: ["state": "indexing", "searched": 2])
        XCTAssertEqual(indexing.coverageLine, "Still reading your sources; results may be incomplete. Searched 2.")
    }
}

extension WithdrawalTests {
    func testDisagreementKeepsBothDatedFiguresLinkedToTheirSources() {
        let docs = ["source_type": "documents", "locator": ["kind": "span_only"]] as [String: Any]
        let mail = ["source_type": "mail", "locator": ["kind": "span_only"]] as [String: Any]
        let values = [["citation": 1, "value": 900, "dated": "2026-01-05"], ["citation": 0, "value": 950]] as [[String: Any]]
        let raw: [String: Any] = ["answer": "They differ.", "citations": [["evidence": docs], ["evidence": mail]], "conflicts": [["figures": values]]]
        let view = AnswerView(raw)
        XCTAssertEqual(view.conflicts.first?.map(\.citation), [1, 0])
        XCTAssertEqual(view.conflicts.first?.map(\.value), ["900", "950"])
        XCTAssertEqual(view.conflicts.first?.first?.dated, "2026-01-05")
        XCTAssertNil(view.conflicts.first?.last?.dated)
        let bad = values + [["citation": 2, "value": 975]]
        XCTAssertTrue(AnswerView(raw.merging(["conflicts": [["figures": bad]]]) { _, new in new }).conflicts.isEmpty)
    }
}

extension WithdrawalTests {
    func testExactConflictValuesNeverNeedANumericJSONRepresentation() {
        let raw: [String: Any] = [
            "citations": [["evidence": ["source_type": "documents"]], ["evidence": ["source_type": "mail"]]],
            "conflicts": [["currency": "EUR", "figures": [
                ["citation": 0, "exact_value": "90071992547409931.12345"],
                ["citation": 1, "exact_value": "90071992547409931.12346"],
            ]]],
        ]
        XCTAssertEqual(AnswerView(raw).conflicts.first?.map(\.value),
                       ["90071992547409931.12345 EUR", "90071992547409931.12346 EUR"])
    }
}
