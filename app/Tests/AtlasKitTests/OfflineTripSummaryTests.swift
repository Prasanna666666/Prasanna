import Foundation
import XCTest
@testable import AtlasKit

final class OfflineTripSummaryTests: XCTestCase {
    func testIncludesStoredTripTimeAndChecklistButNotPrivateFieldsByDefault() throws {
        let trip = OwnRecord(id: "trip-1", title: "Test trip", date: "", version: 3, fields: [
            "starts": "2027-02-27T13:15:00+05:30", "starts_zone": "Asia/Kolkata",
            "booking": "BOOKING-PRIVATE", "note": "PASSPORT-PRIVATE",
            "packing_checklist": "1\tCamera\n0\tCharger", "route_checked": "yes"
        ])
        let summary = try XCTUnwrap(OfflineTripSummary.render(trip, includePacking: false))
        XCTAssertTrue(summary.contains("Asia/Kolkata"))
        XCTAssertTrue(summary.contains("[x]"))
        XCTAssertFalse(summary.contains("Charger"))
        XCTAssertFalse(summary.contains("BOOKING-PRIVATE"))
        XCTAssertFalse(summary.contains("PASSPORT-PRIVATE"))
        XCTAssertTrue(summary.contains("not a ticket"))
        let withPacking = try XCTUnwrap(OfflineTripSummary.render(trip, includePacking: true))
        XCTAssertTrue(withPacking.contains("[x] Camera"))
        XCTAssertTrue(withPacking.contains("[ ] Charger"))
    }

    func testRefusesUnscheduledOrPastJournalRows() {
        let blank = OwnRecord(id: "trip", title: "Unscheduled", date: "", version: 1, fields: [:])
        let visited = OwnRecord(id: "trip", title: "Past", date: "", version: 2, fields: [
            "starts": "2026-03-24T11:00:00+01:00", "journey_status": "visited"
        ])
        XCTAssertNil(OfflineTripSummary.render(blank, includePacking: false))
        XCTAssertNil(OfflineTripSummary.render(visited, includePacking: false))
    }
}

extension OfflineTripSummaryTests {
    func testCalendarFilePreservesInstantsAndDoesNotExposeNotesOrInviteAnyone() throws {
        let title = "India, day 1; plan \\ " + String(repeating: "旅", count: 65) + "\nATTENDEE:someone@example.invalid"
        let trip = OwnRecord(id: "PRIVATE-ID", title: title, date: "", version: 1, fields: [
            "starts": "2027-02-27T13:15:00+05:30", "starts_zone": "Asia/Kolkata",
            "ends": "2027-03-03T16:45:00+05:30", "ends_zone": "Asia/Kolkata", "note": "PASSPORT-PRIVATE",
            "booking": "BOOKING-PRIVATE", "packing_checklist": "0\tPRIVATE-CHECKLIST"
        ])
        let now = Date(timeIntervalSince1970: 0)
        let anonymous = try XCTUnwrap(OfflineTripSummary.calendarFile(trip, now: now))
        XCTAssertTrue(anonymous.contains("DTSTART:20270227T074500Z\r\n"))
        XCTAssertTrue(anonymous.contains("DTEND:20270303T111500Z\r\n"))
        XCTAssertTrue(anonymous.contains("DTSTAMP:19700101T000000Z\r\n"))
        XCTAssertTrue(anonymous.contains("SUMMARY:Planned trip\r\n"))
        XCTAssertTrue(anonymous.contains("TRANSP:TRANSPARENT\r\n") && anonymous.contains("STATUS:TENTATIVE\r\n"))
        for privateValue in ["India", "PRIVATE-ID", "PASSPORT-PRIVATE", "BOOKING-PRIVATE", "PRIVATE-CHECKLIST"] {
            XCTAssertFalse(anonymous.contains(privateValue))
        }
        let named = try XCTUnwrap(OfflineTripSummary.calendarFile(trip, includeTitle: true, now: now))
        XCTAssertTrue(named.components(separatedBy: "\r\n").allSatisfy { $0.utf8.count <= 75 })
        let unfolded = named.replacingOccurrences(of: "\r\n ", with: "")
        XCTAssertTrue(unfolded.contains(#"SUMMARY:India\, day 1\; plan \\"#))
        XCTAssertFalse(unfolded.contains("\r\nATTENDEE:"))
        XCTAssertEqual(named.components(separatedBy: "\r\n").first { $0.hasPrefix("UID:") },
                       anonymous.components(separatedBy: "\r\n").first { $0.hasPrefix("UID:") })
    }

    func testCalendarFileRefusesAnEndBeforeDepartureAndDoesNotInventADuration() throws {
        let startsOnly = OwnRecord(id: "trip", title: "Future plan", date: "", version: 1, fields: [
            "starts": "2027-02-27T13:15:00+05:30", "starts_zone": "Asia/Kolkata"
        ])
        let noEnd = try XCTUnwrap(OfflineTripSummary.calendarFile(startsOnly))
        XCTAssertFalse(noEnd.contains("DTEND:"))
        let invalid = OwnRecord(id: "trip", title: "Future plan", date: "", version: 1, fields: [
            "starts": "2027-02-27T13:15:00+05:30", "ends": "2027-02-27T13:00:00+05:30"
        ])
        XCTAssertNil(OfflineTripSummary.calendarFile(invalid))
    }
}

extension OfflineTripSummaryTests {
    func testCalendarBlockExportsOnlyTheChosenTimesAndRemainsTentative() throws {
        let start = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-19T13:15:00Z"))
        let end = start.addingTimeInterval(1_800)
        let generic = try XCTUnwrap(OfflineTripSummary.calendarBlockFile(start: start, end: end, now: start))
        XCTAssertTrue(generic.contains("DTSTART:20261219T131500Z\r\nDTEND:20261219T134500Z"))
        XCTAssertTrue(generic.contains("SUMMARY:Tentative Atlas block"))
        XCTAssertTrue(generic.contains("CLASS:PRIVATE\r\nSTATUS:TENTATIVE\r\nTRANSP:TRANSPARENT"))
        for property in ["ATTENDEE:", "ORGANIZER:", "METHOD:", "URL:", "DESCRIPTION:"] {
            XCTAssertFalse(generic.contains(property))
        }
        let named = try XCTUnwrap(OfflineTripSummary.calendarBlockFile(start: start, end: end,
                                                                       title: "Focus; catch up\nATTENDEE:sensitive", now: start))
        XCTAssertTrue(named.contains("SUMMARY:Focus\\; catch upATTENDEE:sensitive"))
        XCTAssertFalse(named.contains("\r\nATTENDEE:"))
        XCTAssertNil(OfflineTripSummary.calendarBlockFile(start: end, end: start))
    }
}
