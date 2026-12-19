import Foundation
import XCTest
@testable import AtlasKit

final class CalculationDetailTests: XCTestCase {
    func testExactResultRetainsLongDecimalsWithoutRounding() {
        let written = "0." + String(repeating: "0", count: 1000) + "42"
        let result: [String: Any] = [
            "kind": "arithmetic", "value": written, "exact": true, "approximate": NSNull(), "clamped": false,
            "basis": ["method": "exact_code_v1", "rule": "rational_expression"],
        ]
        XCTAssertEqual(CalculationDetail(result, mode: .arithmetic, args: ["1/2"])?.exactValue, written)
    }

    func testRateResultRequiresTheSameCurrencyAndDateAndCannotReadAsLive() {
        let args = ["0.01", "EUR", "INR", "87.234", "2026-12-18"]
        let result: [String: Any] = [
            "kind": "apply_rate", "value": "0.87234", "exact": true, "approximate": NSNull(), "clamped": false,
            "basis": ["method": "exact_code_v1", "rule": "owner_dated_rate", "source_currency": "EUR",
                      "target_currency": "INR", "multiplier": "43617/500", "rate_date": "2026-12-18"],
        ]
        let decoded = CalculationDetail(result, mode: .applyRate, args: args)
        XCTAssertEqual(decoded?.unit, "INR")
        XCTAssertTrue(decoded?.basis.contains("Not a live or verified rate.") == true)
        XCTAssertNil(CalculationDetail(result, mode: .applyRate, args: ["0.01", "EUR", "USD", "87.234", "2026-12-18"]))
        XCTAssertNil(CalculationDetail(result, mode: .applyRate, args: ["0.01", "EUR", "INR", "87.234", "2026-12-19"]))
    }
}
