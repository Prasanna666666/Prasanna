import Foundation
import XCTest
@testable import AtlasKit

final class PortfolioPreviewTests: XCTestCase {
    func testMissingFXDoesNotDecodeAsZeroAllocation() throws {
        let data = Data(#"""
        {
          "priced_on": "2026-12-12", "totals_by_currency": {"EUR": 1234, "GBP": 1234},
          "status": "missing_fx", "exposures": [
            {"instrument_id": "test", "currency": "EUR", "value_minor": 1234,
             "actual_bps": null, "target_bps": null, "difference_bps": null}
          ]
        }
        """#.utf8)
        let result = try JSONDecoder().decode(PortfolioPreview.self, from: data)
        XCTAssertEqual(result.status, .missingFX)
        XCTAssertEqual(result.totalsByCurrency["GBP"], 1234)
        XCTAssertEqual(result.pricedOn, "2026-12-12")
        XCTAssertNil(result.exposures.first?.actualBps)
        XCTAssertNil(result.performance)
    }
    func testTimeWeightedReturnUsesTheSignedBasisPointsFromCore() throws {
        let data = Data(#"""
        {
          "priced_on": "2026-12-12", "totals_by_currency": {"EUR": 900}, "status": "priced_snapshot",
          "exposures": [],
          "performance": {"start": "2026-10-12", "end": "2026-12-12", "currency": "EUR",
                          "period_count": 2, "return_bps": -250, "net_external_flow_minor": -75}
        }
        """#.utf8)
        let result = try JSONDecoder().decode(PortfolioPreview.self, from: data)
        XCTAssertEqual(result.performance?.returnBps, -250)
        XCTAssertEqual(result.performance?.netExternalFlowMinor, -75)
        XCTAssertEqual(result.performance?.periodCount, 2)
        XCTAssertNil(result.performance?.depositedMinor) // Older Core receipts still decode.
    }

    func testBenchmarkDecodesSignedPercentagePointDifference() throws {
        let data = Data(#"""
        {"priced_on":"2026-12-12","totals_by_currency":{"EUR":1234},"status":"priced_snapshot","exposures":[],
         "benchmark":{"label":"Example total return","return_bps":1500,"portfolio_minus_bps":-188}}
        """#.utf8)
        let result = try JSONDecoder().decode(PortfolioPreview.self, from: data)
        XCTAssertEqual(result.benchmark?.label, "Example total return")
        XCTAssertEqual(result.benchmark?.returnBps, 1500)
        XCTAssertEqual(result.benchmark?.portfolioMinusBps, -188)
    }

}

extension PortfolioPreviewTests {
    func testAllocationScenarioConservesSameCurrencyValueAndDoesNotMutateSnapshot() throws {
        let data = Data(#"""
        {"priced_on":"2026-12-12","totals_by_currency":{"EUR":10000},"status":"priced_snapshot","exposures":[
         {"instrument_id":"a","currency":"EUR","value_minor":6000},
         {"instrument_id":"b","currency":"EUR","value_minor":3000},
         {"instrument_id":"c","currency":"EUR","value_minor":1000}]}
        """#.utf8)
        let preview = try JSONDecoder().decode(PortfolioPreview.self, from: data)
        let result = try XCTUnwrap(preview.allocationScenario(from: "a", to: "b", amount: "2500"))
        XCTAssertEqual(result.currency, "EUR")
        XCTAssertEqual(result.source.afterMinor, 3500)
        XCTAssertEqual(result.destination.afterMinor, 5500)
        XCTAssertEqual(result.source.afterBps, 3500)
        XCTAssertEqual(result.destination.afterBps, 5500)
        XCTAssertEqual(preview.exposures.first?.valueMinor, 6000)
        XCTAssertNil(preview.allocationScenario(from: "a", to: "a", amount: "2500"))
        XCTAssertNil(preview.allocationScenario(from: "b", to: "a", amount: "3001"))
        XCTAssertNil(preview.allocationScenario(from: "b", to: "a", amount: "0.5"))
    }
}

extension PortfolioPreviewTests {
    func testDatedExposureShowsOnlyWellFormedSuppliedPositionReferences() throws {
        let data = Data(#"""
        {"priced_on":"2026-12-12","totals_by_currency":{"EUR":900},"status":"priced_snapshot","exposures":[
         {"instrument_id":"test","currency":"EUR","value_minor":900,
          "sources":[["account-1","pie-x","lot-3"],["malformed"],["","pie-x","lot-5"]]}]}
        """#.utf8)
        let entry = try XCTUnwrap(JSONDecoder().decode(PortfolioPreview.self, from: data).exposures.first)
        XCTAssertEqual(entry.suppliedPositions.map(\.position), ["lot-3"])
        XCTAssertEqual(entry.suppliedPositions.first?.account, "account-1")
    }
}

extension PortfolioPreviewTests {
    func testSnapshotComparisonUsesExactComparableTotalsAndNotReturn() throws {
        func snapshot(_ date: String, _ currency: String, _ total: Int, exposure: Int? = nil) throws -> PortfolioPreview {
            let raw: [String: Any] = [
                "priced_on": date, "status": "priced_snapshot", "totals_by_currency": [currency: total],
                "exposures": [["instrument_id": "TEST", "value_minor": exposure ?? total, "currency": currency]]
            ]
            return try JSONDecoder().decode(PortfolioPreview.self, from: JSONSerialization.data(withJSONObject: raw))
        }
        let earlier = try snapshot("2026-12-01", "EUR", 12_345)
        let later = try snapshot("2026-12-11", "EUR", 12_340)
        XCTAssertEqual(later.compareSnapshot(earlier)?.differenceMinor, -5)
        XCTAssertEqual(earlier.compareSnapshot(later)?.earlier, "2026-12-01")
        XCTAssertNil(earlier.compareSnapshot(earlier))
        XCTAssertNil(earlier.compareSnapshot(try snapshot("2026-12-11", "USD", 20)))
        XCTAssertNil(earlier.compareSnapshot(try snapshot("2026-12-11", "EUR", 20, exposure: 19)))
    }
}

extension PortfolioPreviewTests {
    func testDisclosedOverlapKeepsCoverageSeparateFromObservedSharedHoldings() throws {
        let data = Data(#"""
        {
          "priced_on":"2026-12-12","totals_by_currency":{"EUR":12000},"status":"priced_snapshot","exposures":[],
          "fund_overlap":{
            "fund_value_bps":8333,"disclosed_value_bps":6250,"overlapping_count":1,
            "rows":[{"instrument_id":"example","fund_ids":["fund-a","fund-b"],"known_bps":2917}]
          }
        }
        """#.utf8)
        let result = try JSONDecoder().decode(PortfolioPreview.self, from: data)
        let overlap = try XCTUnwrap(result.fundOverlap)
        XCTAssertEqual(overlap.fundValueBps, 8333)
        XCTAssertEqual(overlap.disclosedValueBps, 6250)
        XCTAssertEqual(overlap.rows.first?.fundIDs, ["fund-a", "fund-b"])
        XCTAssertEqual(overlap.rows.first?.knownBps, 2917)
    }
}
