import Foundation
import XCTest
@testable import AtlasKit

final class HomeEnergyComparisonTests: XCTestCase {
    func testFlatTariffSupportsDecimalPointOrCommaAndKeepsBoundedExactArithmetic() throws {
        let rate = try XCTUnwrap(HomeEnergyReport.flatRateEUR("0,335"))
        XCTAssertEqual(rate, HomeEnergyReport.flatRateEUR("0.335"))
        XCTAssertEqual(HomeEnergyReport.energyCostEUR(wattHours: 1000, at: rate), Decimal(string: "0.34"))
        XCTAssertEqual(HomeEnergyReport.energyCostEUR(wattHours: 2500, at: rate), Decimal(string: "0.84"))
        XCTAssertEqual(HomeEnergyReport.energyCostEUR(wattHours: 0, at: 0), 0)
        XCTAssertNil(HomeEnergyReport.energyCostEUR(wattHours: -1, at: rate))
        for bad in ["", "-0.20", "0.1.2", "0.1 €", "1e2", "1,200.20"] {
            XCTAssertNil(HomeEnergyReport.flatRateEUR(bad))
        }
    }

    func testDifferentElapsedHalvesAreOnlyDisplayedWithCompleteReconciledData() {
        var summary: [String: Any] = [
            "starts_at": "2026-10-24T22:00:00+00:00", "ends_at": "2026-10-25T23:00:00+00:00",
            "measured_wh": 2500, "estimated_wh": 0, "measured_seconds": 90000,
            "estimated_seconds": 0, "missing_seconds": 0,
            "comparison": ["split_at": "2026-10-25T10:30:00+00:00", "earlier_wh": 1000, "later_wh": 1500]
        ]
        guard case .available(let report) = HomeEnergyOutcome.parse(["status": "available", "summary": summary]) else {
            return XCTFail("valid report should decode")
        }
        XCTAssertEqual(report.comparison?.later, 1500)
        summary["comparison"] = ["split_at": "2026-10-25T10:30:00+00:00", "earlier_wh": 1000, "later_wh": 0]
        guard case .available(let inconsistent) = HomeEnergyOutcome.parse(["status": "available", "summary": summary]) else {
            return XCTFail("the underlying report remains valid")
        }
        XCTAssertNil(inconsistent.comparison)
    }
}

extension HomeEnergyComparisonTests {
    func testRateChangeUsesOnlySelectedCompleteDaysAndRoundsTheTotalOnce() throws {
        let days = [HomeEnergyReport.MeasuredDay(id: "2026-12-01", energyWh: 20),
                    HomeEnergyReport.MeasuredDay(id: "2026-12-04", energyWh: 20)]
        let result = try XCTUnwrap(HomeEnergyReport.rateChangeCost(
            measuredDays: days, newRateDay: "2026-12-04", previousRate: 0.21, newRate: 0.21
        ))
        XCTAssertEqual(result.earlierDays, 1)
        XCTAssertEqual(result.laterDays, 1)
        XCTAssertEqual(result.totalEUR, Decimal(string: "0.01"))
        XCTAssertNil(HomeEnergyReport.rateChangeCost(measuredDays: days, newRateDay: "2026-12-01", previousRate: 0, newRate: 0.1))
        XCTAssertNil(HomeEnergyReport.rateChangeCost(measuredDays: days, newRateDay: "2026-12-32", previousRate: 0, newRate: 0.1))
    }
}

extension HomeEnergyComparisonTests {
    func testWeeklyComparisonUsesConsecutiveCompleteDaysOnlyAndDoesNotOverflow() throws {
        let days = (1...14).map {
            HomeEnergyReport.MeasuredDay(id: String(format: "2026-12-%02d", $0), energyWh: $0 <= 7 ? 1_000 : 2_000)
        }
        let weeks = try XCTUnwrap(HomeEnergyReport.adjacentMeasuredWeeks(days))
        XCTAssertEqual(weeks.earlier.firstDay, "2026-12-01")
        XCTAssertEqual(weeks.later.lastDay, "2026-12-14")
        XCTAssertEqual(weeks.earlier.wattHours, 7_000)
        XCTAssertEqual(weeks.later.wattHours, 14_000)
        var broken = days
        broken[6] = .init(id: "2026-12-06", energyWh: 1)
        XCTAssertNil(HomeEnergyReport.adjacentMeasuredWeeks(broken))
        broken = days
        broken[1] = .init(id: "2026-12-02", energyWh: Int.max)
        XCTAssertNil(HomeEnergyReport.adjacentMeasuredWeeks(broken))
    }
}

extension HomeEnergyComparisonTests {
    func testSelectedStartDoesNotSkipAGapOrBorrowFromAnotherPeriod() throws {
        let days = [28, 29, 30, 31].map {
            HomeEnergyReport.MeasuredDay(id: "2026-10-\($0)", energyWh: $0)
        } + [.init(id: "2026-11-01", energyWh: 1)]
        let pair = try XCTUnwrap(HomeEnergyReport.measuredPeriods(days, firstDay: "2026-10-29", length: 2))
        XCTAssertEqual(pair.earlier.wattHours, 59)
        XCTAssertEqual(pair.later.wattHours, 32)
        XCTAssertEqual(pair.later.lastDay, "2026-11-01")
        XCTAssertNil(HomeEnergyReport.measuredPeriods(days, firstDay: "2026-10-30", length: 2))
        XCTAssertNil(HomeEnergyReport.measuredPeriods(days.filter { $0.id != "2026-10-30" }, firstDay: "2026-10-28", length: 2))
        XCTAssertNil(HomeEnergyReport.measuredPeriods(days, length: 32))
    }
}

extension HomeEnergyComparisonTests {
    func testSeveralDatedRatesPriceOnlyCompleteDaysAndRoundTheTotalOnce() throws {
        let days: [HomeEnergyReport.MeasuredDay] = [
            .init(id: "2026-12-01", energyWh: 10_000),
            .init(id: "2026-12-02", energyWh: 20),
            .init(id: "2026-12-05", energyWh: 20),
            .init(id: "2026-12-06", energyWh: 1000)
        ]
        let first = HomeEnergyReport.DatedRate(startDay: "2026-12-02", eurPerKWh: 0.21)
        let second = HomeEnergyReport.DatedRate(startDay: "2026-12-04", eurPerKWh: 0.21)
        let third = HomeEnergyReport.DatedRate(startDay: "2026-12-06", eurPerKWh: 0.33)
        let summary = try XCTUnwrap(HomeEnergyReport.datedTariffCost(days.reversed().map { $0 }, rates: [third, first, second]))
        XCTAssertEqual(summary.totalEUR, Decimal(string: "0.34"))
        XCTAssertEqual(summary.pricedDays, 3)
        XCTAssertEqual(summary.unpricedDays, 1)
        XCTAssertEqual(summary.firstPricedDay, "2026-12-02")
        XCTAssertEqual(summary.lastPricedDay, "2026-12-06")
        XCTAssertNil(HomeEnergyReport.datedTariffCost(days, rates: [first, first, second]))
        XCTAssertNil(HomeEnergyReport.datedTariffCost(days + [days[0]], rates: [first, second]))
        XCTAssertNil(HomeEnergyReport.datedTariffCost(days, rates: [first, .init(startDay: "2026-02-30", eurPerKWh: 0.3)]))
        XCTAssertNil(HomeEnergyReport.datedTariffCost([days[0]], rates: [first, second]))
    }
}
