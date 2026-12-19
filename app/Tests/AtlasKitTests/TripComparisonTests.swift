import Foundation
import XCTest
@testable import AtlasKit

final class TripComparisonTests: XCTestCase {
    func testMissingCostsStayUnknownWhenTheCoreComparisonIsDecoded() throws {
        let raw = Data(#"""
        {"currency":"EUR","budget_minor":90000,"status":"supplied_quotes_only","lowest_cost_ids":[],"options":[
          {"id":"a","missing":[],"total_minor":93000,"remaining_budget_minor":-3000,"entry":"not_checked","diet":"reviewed","access":"concern"},
          {"id":"b","missing":["stay_minor"],"total_minor":null,"remaining_budget_minor":null,"entry":"not_checked","diet":"not_checked","access":"reviewed"}
        ]}
        """#.utf8)
        let result = try TripComparison.decode(raw)
        XCTAssertEqual(result.currency, "EUR")
        XCTAssertEqual(result.budgetMinor, 90000)
        XCTAssertTrue(result.lowestCostIds.isEmpty)
        XCTAssertEqual(result.options.first?.remainingBudgetMinor, -3000)
        XCTAssertEqual(result.options.last?.missing, ["stay_minor"])
        XCTAssertNil(result.options.last?.totalMinor)
    }
}

final class TripQuoteFormTests: XCTestCase {
    func testFormPreservesUnknownVersusIncludedAndDoesNotConvertCurrency() throws {
        var form = TripQuoteForm()
        form.currency = .inr
        form.budget = "35000"
        form.options[0].transport = "1,25"
        form.options[0].other = "0"
        form.options[0].dietary = .concern
        let payload = try XCTUnwrap(try JSONSerialization.jsonObject(with: form.request()) as? [String: Any])
        let first = try XCTUnwrap((payload["options"] as? [[String: Any]])?.first)
        XCTAssertEqual(payload["currency"] as? String, "INR")
        XCTAssertEqual(payload["budget_minor"] as? Int, 3_500_000)
        XCTAssertEqual(first["route_minor"] as? Int, 125)
        XCTAssertTrue(first["stay_minor"] is NSNull)
        XCTAssertEqual(first["other_minor"] as? Int, 0)
        XCTAssertEqual(first["diet"] as? String, "concern")
    }

    func testAmountsRefuseGroupingAndPrecisionLoss() throws {
        XCTAssertThrowsError(try TripQuoteCurrency.eur.minorUnits("1,234.50"))
        XCTAssertThrowsError(try TripQuoteCurrency.jpy.minorUnits("15.25"))
        XCTAssertEqual(try TripQuoteCurrency.jpy.minorUnits("15"), 15)
        XCTAssertThrowsError(try TripQuoteCurrency.eur.minorUnits("10000000"))
        XCTAssertNil(try TripQuoteCurrency.gbp.minorUnits(" "))
    }
}

extension TripComparisonTests {
    func testRegionalQuotesUseExactCurrencyAndRejectAmbiguousGrouping() throws {
        let dutch = Locale(identifier: "nl_NL")
        let indian = Locale(identifier: "en_IN")
        XCTAssertEqual(try TripQuoteCurrency.eur.minorUnits("1234,50", locale: dutch), 123_450)
        XCTAssertEqual(try TripQuoteCurrency.inr.minorUnits("1234.50", locale: indian), 123_450)
        XCTAssertThrowsError(try TripQuoteCurrency.eur.minorUnits("1.234,50", locale: dutch))
        XCTAssertThrowsError(try TripQuoteCurrency.inr.minorUnits("1,23,456.50", locale: indian))
        XCTAssertThrowsError(try TripQuoteCurrency.eur.minorUnits("12.50", locale: dutch))
        XCTAssertThrowsError(try TripQuoteCurrency.inr.minorUnits("12,50", locale: indian))
        XCTAssertTrue(TripQuoteCurrency.eur.displayed(123_450, locale: dutch).hasSuffix("(EUR)"))
        XCTAssertTrue(TripQuoteCurrency.inr.displayed(123_450, locale: indian).hasSuffix("(INR)"))
        var trip = TripQuoteForm()
        trip.currency = .inr
        trip.budget = "2500.50"
        let wire = try XCTUnwrap(try JSONSerialization.jsonObject(with: trip.request(locale: indian)) as? [String: Any])
        XCTAssertEqual(wire["currency"] as? String, "INR")
        XCTAssertEqual(wire["budget_minor"] as? Int, 250_050)
        XCTAssertThrowsError(try trip.request(locale: dutch))
    }
}
