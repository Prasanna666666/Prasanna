import XCTest
@testable import AtlasKit

final class FinanceMonthEvidenceTests: XCTestCase {
    func testOwnerCanSeeAnExactPageWithoutSubstitutingAResponseFromAnotherCurrency() {
        let response: [String: Any] = [
            "state": "ready", "currency": "EUR", "month": "2026-12", "count": 1, "offset": 0,
            "income": "0.00", "expense": "8.20", "net": "-8.20", "next": NSNull(), "previous": NSNull(),
            "rows": [["record_id": "expense-1", "date": "2026-12-01", "amount": "8.20", "kind": "expense", "payee": "Market",
                      "category": "groceries", "label_trimmed": false]],
        ]
        guard case .loaded(let page)? = FinanceMonthEvidence.decode(response, month: "2026-12", currency: "EUR") else {
            return XCTFail("The checked exact page should open")
        }
        XCTAssertEqual(page.expense, "€8.20")
        XCTAssertEqual(page.net, "-€8.20")
        XCTAssertEqual(page.rows.first?.id, "expense-1")
        XCTAssertNil(FinanceMonthEvidence.decode(response, month: "2026-12", currency: "INR"))
        XCTAssertNil(FinanceMonthEvidence.decode(response, month: "2026-11", currency: "EUR"))
        XCTAssertFalse(FinanceMonthEvidence.matches(month: "2026-13", currency: "EUR"))
    }
}
