import XCTest
@testable import AtlasKit

final class FinanceTests: XCTestCase {
    private let ready: [String: Any] = [
        "state": "ready", "currency": "EUR", "transaction_count": 6, "computed_by_code": true,
        "months": [["month": "2026-09", "total": "150.30"], ["month": "2026-10", "total": "412.60"]],
        "latest": ["month": "2026-10", "total": "412.60", "categories": [["category": "rent", "total": "412.30"], ["category": "tea", "total": "0.30"]], "previous_total": "150.30", "delta": "262.30", "percent": "174.5"],
    ]

    func testTheSummaryIsShownExactlyAsTheCoreComputedItWithTheBasisStated() {
        guard case .loaded(let view) = FinanceOutcome.from(ready) else { return XCTFail("expected a summary") }
        XCTAssertEqual(view.monthTitle, "October 2026")
        XCTAssertEqual(view.total, "€412.60")
        XCTAssertEqual(view.categories, [FinanceView.Line(label: "rent", amount: "€412.30"), FinanceView.Line(label: "tea", amount: "€0.30")])
        XCTAssertEqual(view.months.map { $0.amount }, ["€150.30", "€412.60"])
        XCTAssertTrue(view.basis.contains("not account balances"))
        XCTAssertTrue(view.basis.contains("6 transactions"))
    }

    func testTheChangeIsLabelledAndTheRoundedPercentageSaysItIsRounded() {
        guard case .loaded(let view) = FinanceOutcome.from(ready) else { return XCTFail() }
        XCTAssertEqual(view.changeLine, "€262.30 more than the month before (€150.30). About 174.5% (rounded).")
        var fewer = ready
        fewer["latest"] = ["month": "2026-10", "total": "100.00", "categories": [], "previous_total": "150.30", "delta": "-50.30", "percent": "-33.5"]
        guard case .loaded(let down) = FinanceOutcome.from(fewer) else { return XCTFail() }
        XCTAssertEqual(down.changeLine, "€50.30 less than the month before (€150.30). About 33.5% (rounded).")
        var first = ready
        first["latest"] = ["month": "2026-10", "total": "100.00", "categories": [], "previous_total": NSNull(), "delta": NSNull(), "percent": NSNull()]
        guard case .loaded(let none) = FinanceOutcome.from(first) else { return XCTFail() }
        XCTAssertNil(none.changeLine)  // no earlier month: nothing is compared
    }

    func testOffEmptyAndUnknownStatesAreDifferentAndNeverBlank() {
        guard case .denied(let text) = FinanceOutcome.from(["state": "denied"]) else { return XCTFail() }
        XCTAssertTrue(text.contains("Turn it on in Settings"))
        XCTAssertNotNil(FinanceOutcome.from(["state": "empty"]).notice)
        guard case .unavailable(.unknownState) = FinanceOutcome.from(["state": "whatever"]) else { return XCTFail() }
        guard case .unavailable(.unknownState) = FinanceOutcome.from(["state": "ready"]) else { return XCTFail() }  // ready without figures fails safe
    }

    func testMonthsAndMoneyAreFormattedWithoutArithmetic() {
        XCTAssertEqual(FinanceOutcome.monthTitle("2026-01"), "January 2026")
        XCTAssertEqual(FinanceOutcome.monthTitle("2026-13"), "2026-13")
        XCTAssertEqual(FinanceOutcome.money("1250.50", currency: "EUR"), "€1250.50")
        XCTAssertEqual(FinanceOutcome.money("-3.00", currency: "USD"), "-USD 3.00")
    }

    func testSensitiveSourcesAreExplainedAndNamedInPlainWords() {
        XCTAssertTrue(SourceNames.isSensitive("finance"))
        XCTAssertTrue(SourceNames.isSensitive("health"))
        XCTAssertFalse(SourceNames.isSensitive("documents"))
        XCTAssertTrue(SourceNames.explanation("finance").hasPrefix("Sensitive."))
        XCTAssertEqual(SourceNames.title("photos"), "Photos")
        XCTAssertTrue(SourceNames.explanation("photos").contains("only when you request a local preview, search or export"))
        XCTAssertEqual(SourceNames.title("mail"), "Mail")
        XCTAssertEqual(SourceNames.title("something_new"), "Something_new")
    }

    func testUnusualExpensesAndPossibleDuplicatesAreShownWithTheCoresExactFiguresAndSaidToBeCounted() {
        let response: [String: Any] = [
            "state": "ready", "currency": "EUR", "transaction_count": 4, "months": [["month": "2026-10", "total": "370.00"]],
            "latest": ["month": "2026-10", "total": "370.00", "categories": [["category": "groceries", "total": "370.00"]]],
            "unusual": [["record_id": "g9", "day": "2026-10-20", "category": "groceries", "currency": "EUR", "amount": "250.00", "typical": "40.00"]],
            "possible_duplicates": [["f3", "f4"]],
        ]
        guard case .loaded(let view) = FinanceOutcome.from(response) else { return XCTFail("loaded") }
        XCTAssertEqual(view.notices.first, "€250.00 for groceries on 2026-10-20 is much more than usual (usually €40.00). It is counted in your totals.")
        XCTAssertEqual(view.notices.last, "One payment may be recorded twice. Both are counted until you check it.")
        XCTAssertEqual(FinanceOutcome.notices(["unusual": [["day": "x"]]]), [])  // an incomplete entry is not shown half-filled
    }
    func testBudgetAndStatementRowsDoNotLoseTheirCurrenciesOrStatus() {
        let response: [String: Any] = ["state": "ready", "currency": "INR", "latest": ["month": "2026-12", "total": "500.00"],
            "other_currencies": [["currency": "USD", "month": "2026-11", "total": "2.00"]],
            "budgets": [["category": "groceries", "currency": "INR", "budget": "400.00", "spent": "500.00", "state": "over"]],
            "statements": [["period_start": "2026-12-01", "period_end": "2026-12-30", "currency": "INR",
                            "closing": "99.99", "computed_closing": "100.00", "state": "differs",
                            "statement_id": "statement-12", "transaction_count": 1, "transaction_ids": ["income-1"]]]]
        guard case .loaded(let view) = FinanceOutcome.from(response) else { return XCTFail("expected Finance view") }
        XCTAssertEqual(view.total, "INR 500.00")
        XCTAssertEqual(view.otherCurrencies.first?.amount, "USD 2.00")
        XCTAssertEqual(view.budgets.first?.amount, "INR 500.00 of INR 400.00 · over budget")
        XCTAssertEqual(view.statements.first?.statedClosing, "INR 99.99")
        XCTAssertEqual(view.statements.first?.explanation, "Recorded transactions imply a closing amount of INR 100.00.")
        XCTAssertEqual(view.statements.first?.statementID, "statement-12")
        XCTAssertEqual(view.statements.first?.transactionIDs, ["income-1"])
    }

    func testMatchedArchivedStatementDoesNotClaimGlobalAccountBalance() {
        let response: [String: Any] = ["state": "ready", "currency": "EUR",
            "latest": ["month": "2026-10", "total": "5.00"],
            "statements": [["period_start": "2026-10-01", "period_end": "2026-10-31", "currency": "EUR",
                            "closing": "340.00", "computed_closing": "340.00", "state": "matched",
                            "statement_id": "legacy-stmt-example", "transaction_count": 1, "transaction_ids": ["one"]]]]
        guard case .loaded(let view) = FinanceOutcome.from(response) else { return XCTFail("expected Finance view") }
        XCTAssertEqual(view.statements.first?.explanation, "Matches the exact archived statement entries.")
        XCTAssertEqual(view.statements.first?.statedClosing, "€340.00")
    }

    func testManualEntryPreservesExactDecimalsAndRejectsGrouping() {
        XCTAssertEqual(FinanceEntry.amount(" 0012,5 "), "12.50")
        XCTAssertEqual(FinanceEntry.amount("1"), "1.00")
        XCTAssertEqual(FinanceEntry.amount("0.02"), "0.02")
        XCTAssertNil(FinanceEntry.amount("0.00"))
        XCTAssertNil(FinanceEntry.amount("1,000.50"))
        XCTAssertNil(FinanceEntry.amount("1.234"))
        XCTAssertEqual(FinanceEntry.amount("1.234567", extendedPrecision: true), "1.234567")
        XCTAssertEqual(FinanceEntry.amount("0.000001", extendedPrecision: true), "0.000001")
        XCTAssertNil(FinanceEntry.amount("1,234", extendedPrecision: true))
        XCTAssertNil(FinanceEntry.amount("0.0000001", extendedPrecision: true))
    }

    func testDutchAndIndianFinanceInputPreservesDecimalAndLocalDateSeparately() throws {
        let dutch = Locale(identifier: "nl_NL")
        let indian = Locale(identifier: "en_IN")
        XCTAssertEqual(FinanceEntry.amount("12,25", locale: dutch), "12.25")
        XCTAssertEqual(FinanceEntry.amount("12.25", locale: indian), "12.25")
        XCTAssertNil(FinanceEntry.amount("12.25", locale: dutch))
        XCTAssertNil(FinanceEntry.amount("12,25", locale: indian))
        XCTAssertEqual(FinanceEntry.amount("12,345678", extendedPrecision: true, locale: dutch), "12.345678")
        XCTAssertEqual(FinanceEntry.amount("12.345678", extendedPrecision: true, locale: indian), "12.345678")
        XCTAssertNil(FinanceEntry.amount("12.345", extendedPrecision: true, locale: dutch))
        XCTAssertNil(FinanceEntry.amount("12,345", extendedPrecision: true, locale: indian))
        XCTAssertNil(FinanceEntry.amount("1.234,56", extendedPrecision: true, locale: dutch))
        XCTAssertNil(FinanceEntry.amount("1,23,456.78", extendedPrecision: true, locale: indian))
        let instant = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-18T19:00:00Z"))
        XCTAssertEqual(FinanceEntry.day(instant, timeZone: try XCTUnwrap(TimeZone(identifier: "Europe/Amsterdam"))), "2026-12-18")
        XCTAssertEqual(FinanceEntry.day(instant, timeZone: try XCTUnwrap(TimeZone(identifier: "Asia/Kolkata"))), "2026-12-19")
    }

    func testIncomeOnlyReportShowsCashFlowWithoutInventingAnExpenseTotal() {
        let reply: [String: Any] = ["state": "empty", "cash_flow": [["currency": "INR", "month": "2026-10",
            "income": "500.25", "expense": "0.00", "net": "500.25"]]]
        guard case .loaded(let view) = FinanceOutcome.from(reply) else { return XCTFail("cash flow is not empty") }
        XCTAssertFalse(view.hasSpending)
        XCTAssertEqual(view.cashFlow.first?.amount, "Income INR 500.25 · Out INR 0.00 · Net INR 500.25")
    }


    func testStatementOnlyIsVisibleWithoutClaimingAReconciliation() {
        let reply: [String: Any] = ["state": "empty", "statements": [
            ["period_start": "2026-12-01", "period_end": "2026-12-30", "currency": "EUR",
             "closing": "55.00", "computed_closing": "55.00", "state": "recorded_only",
             "statement_id": "saved-statement", "transaction_count": 0, "transaction_ids": [String]()],
        ]]
        guard case .loaded(let view) = FinanceOutcome.from(reply) else { return XCTFail("show stated balance") }
        XCTAssertFalse(view.hasSpending)
        XCTAssertEqual(view.statements.first?.statedClosing, "€55.00")
        XCTAssertEqual(view.statements.first?.explanation, "No recorded transactions to compare with this statement.")
    }

    func testBillPaymentReviewIsScopedToAValidPlanAndNeverInferredFromAnExpenseAlone() {
        let row: [String: String] = ["description": "Power", "due_date": "2026-12-10", "amount": "40.00", "currency": "EUR",
            "plan_id": "manual-fin-83456789-abcd-ef01-2345-678901234567", "expense_match": "unique", "matching_expense_id": "expense-record-1"]
        guard case .loaded(let unreviewed) = FinanceOutcome.from(["state": "empty", "planned_bills": [row]]) else { return XCTFail("show bill") }
        XCTAssertNil(unreviewed.plannedBills.first?.paymentState)
        let updated = row.merging(["payment_state": "confirmed", "payment_review": String(repeating: "a", count: 64)]) { _, new in new }
        guard case .loaded(let reviewed) = FinanceOutcome.from(["state": "empty", "planned_bills": [updated]]) else { return XCTFail("show reviewed bill") }
        XCTAssertEqual(reviewed.plannedBills.first?.paymentState, .confirmed)
        XCTAssertEqual(reviewed.plannedBills.first?.paymentReview?.count, 64)
    }
}
