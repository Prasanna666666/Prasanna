import Foundation
import XCTest
@testable import AtlasKit

final class FinanceArchiveTests: XCTestCase {
    func testOlderArchivedPageUsesTheExactRequestedSnapshotAndArchive() {
        let digest = String(repeating: "a", count: 64)
        let other = String(repeating: "b", count: 64)
        var page: [String: Any] = [
            "state": "ready", "archive": "document_amounts", "total": 26, "offset": 25,
            "rows": [["id": "legacy-doc-" + digest, "date": "2026-04-17", "label": "Synthetic archived invoice",
                     "amount": "40.00", "currency": "INR", "vat": "2.50"]],
            "next": NSNull(), "previous": "0:" + digest,
        ]
        guard case .ready(let parsed)? = FinanceArchivePage.decode(page, expecting: .documents, cursor: "25:" + digest) else {
            return XCTFail("valid page should be readable")
        }
        XCTAssertEqual(parsed.rows.first?.amount, "INR 40.00")
        XCTAssertEqual(parsed.rows.first?.details, ["Recorded VAT: INR 2.50"])
        XCTAssertNil(FinanceArchivePage.decode(page, expecting: .holdings, cursor: "25:" + digest))
        XCTAssertNil(FinanceArchivePage.decode(page, expecting: .documents, cursor: nil))
        page["previous"] = "0:" + other
        XCTAssertNil(FinanceArchivePage.decode(page, expecting: .documents, cursor: "25:" + digest))
        XCTAssertNil(FinanceArchivePage.decode(["state": "denied", "rows": []], expecting: .documents, cursor: nil))
    }
}

extension FinanceArchiveTests {
    func testMissingLegacyDocumentDateAmountOrCurrencyIsNotInvented() {
        let wire: [String: Any] = [
            "state": "ready", "archive": "document_amounts", "total": 2, "offset": 0,
            "rows": [
                ["id": "legacy-doc-" + String(repeating: "a", count: 64), "label": "No date or currency", "amount": "12.25"],
                ["id": "legacy-doc-" + String(repeating: "b", count: 64), "label": "No amount", "date": "2026-04-17", "currency": "EUR"],
            ],
            "next": NSNull(), "previous": NSNull(),
        ]
        guard case .ready(let page)? = FinanceArchivePage.decode(wire, expecting: .documents, cursor: nil) else {
            return XCTFail("incomplete document rows should be readable")
        }
        XCTAssertEqual(page.rows.map(\.amount), ["12.25 (currency not recorded)", "Amount not recorded"])
        XCTAssertEqual(page.rows.map(\.date), ["Date not recorded", "2026-04-17"])
    }
}
