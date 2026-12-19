import AtlasKit
import XCTest

final class HeatingDraftTests: XCTestCase {
    func testWeeklyOverlapIsInteriorOnlyAndDaySpecific() throws {
        let one = try XCTUnwrap(HeatingInterval(weekday: 1, start: "06:00", end: "08:00", celsius: "18,5"))
        XCTAssertTrue(one.overlaps(try XCTUnwrap(HeatingInterval(weekday: 1, start: "07:59", end: "09:00", celsius: "19"))))
        XCTAssertFalse(one.overlaps(try XCTUnwrap(HeatingInterval(weekday: 1, start: "08:00", end: "09:00", celsius: "19"))))
        XCTAssertFalse(one.overlaps(try XCTUnwrap(HeatingInterval(weekday: 2, start: "06:00", end: "08:00", celsius: "19"))))
        XCTAssertNil(HeatingInterval(weekday: 1, start: "23:00", end: "00:00", celsius: "19"))
        XCTAssertNil(HeatingInterval(weekday: 1, start: "24:00", end: "24:00", celsius: "19"))
    }

    func testCivilDatesAndEndOfDayAreNotTakenFromCurrentMachineZone() throws {
        XCTAssertEqual(HeatingInterval.weekday(on: "2026-03-29"), 7)
        XCTAssertNil(HeatingInterval.weekday(on: "2026-02-29"))
        let overnightEnd = try XCTUnwrap(HeatingInterval(weekday: 7, start: "22:00", end: "24:00", celsius: "17"))
        XCTAssertEqual(HeatingInterval.wallInput(date: "2026-03-29", minute: overnightEnd.endMinute), "2026-03-30T00:00")
        XCTAssertEqual(HeatingInterval.wallInput(date: "2026-12-31", minute: overnightEnd.endMinute), "2027-01-01T00:00")
    }
    func testRatedEnergyIsAnExactNominalScenarioAndRejectsOverlap() throws {
        let first = try XCTUnwrap(HeatingInterval(weekday: 1, start: "06:00", end: "06:30", celsius: "18"))
        let second = try XCTUnwrap(HeatingInterval(weekday: 2, start: "06:00", end: "07:00", celsius: "18"))
        XCTAssertEqual(HeatingInterval.nominalWeekKWh(intervals: [first, second], ratedWatts: "1500"), 2.25)
        XCTAssertNil(HeatingInterval.nominalWeekKWh(intervals: [first, first], ratedWatts: "1500"))
        XCTAssertNil(HeatingInterval.nominalWeekKWh(intervals: [first], ratedWatts: "15.5"))
    }
}

extension HeatingDraftTests {
    func testStoredPlanRoundTripsAndRejectsUnsupportedZonesAndOverlaps() throws {
        let late = try XCTUnwrap(HeatingInterval(weekday: 7, start: "23:00", end: "24:00", celsius: "18,5"))
        let early = try XCTUnwrap(HeatingInterval(weekday: 1, start: "06:00", end: "07:00", celsius: "20"))
        let plan = try XCTUnwrap(HeatingPlan(zone: "Europe/Amsterdam", intervals: [late, early]))
        XCTAssertEqual(HeatingPlan.decode(try plan.encode()), plan)
        XCTAssertEqual(plan.intervals, [early, late])
        XCTAssertNil(HeatingPlan(zone: "fake/zone", intervals: [late]))
        XCTAssertNil(HeatingPlan(zone: "Europe/Amsterdam", intervals: [early, early]))
        XCTAssertNil(HeatingPlan.decode(Data(repeating: 0, count: 8_193)))
        XCTAssertNil(HeatingPlan.decode(Data(#"{"version":2,"zone":"UTC","rows":[]}"#.utf8)))
    }
}

extension HeatingDraftTests {
    func testDatedHeatingElapsedTimeUsesDefiniteInstantsAcrossClockChange() throws {
        func boundary(_ local: String, _ utc: String, _ offset: Int, state: String = "exact") throws -> LocalTimePreview {
            let raw = """
            {"local_minute":"\(local)","time_zone":"Europe/Amsterdam","state":"\(state)","choices":[{"utc":"\(utc)","offset_seconds":\(offset)}]}
            """
            return try JSONDecoder().decode(LocalTimePreview.self, from: Data(raw.utf8))
        }
        let start = try boundary("2026-03-29T01:00", "2026-03-29T00:00:00Z", 3600)
        let end = try boundary("2026-03-29T04:00", "2026-03-29T02:00:00Z", 7200)
        XCTAssertEqual(HeatingInterval.elapsedSeconds(from: start, to: end), 7200)
        XCTAssertNil(HeatingInterval.elapsedSeconds(from: end, to: start))
        let wrong = try boundary("2026-03-29T04:00", "2026-03-29T02:00:00Z", 3600)
        XCTAssertNil(HeatingInterval.elapsedSeconds(from: start, to: wrong))
        let repeated = try boundary("2026-10-25T02:00", "2026-10-25T00:00:00Z", 7200, state: "ambiguous")
        XCTAssertNil(HeatingInterval.elapsedSeconds(from: start, to: repeated))
    }
}
