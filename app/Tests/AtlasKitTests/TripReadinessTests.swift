import AtlasKit
import XCTest

final class TripReadinessTests: XCTestCase {
    func testUpcomingUsesExactDeparturesAndDoesNotAssumePackingIsComplete() throws {
        func trip(_ id: String, _ start: String, _ state: String) -> OwnRecord {
            guard case .loaded(let rows) = RecordsOutcome.from(["records": [["id": id, "title": id, "date": "2026-12-16", "version": 1,
                "fields": ["starts": start, "starts_zone": "UTC", "journey_status": state]]]]) else {
                fatalError("invalid test fixture")
            }
            return rows[0]
        }
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-16T12:00:00Z"))
        let rows = TripReadiness.upcoming([
            trip("second", "2026-12-17T09:30:00Z", "planned"), trip("first", "2026-12-17T10:00:00+02:00", "planned"),
            trip("past", "2026-12-16T10:00:00Z", "planned"), trip("cancelled", "2026-12-17T08:00:00Z", "not_taken"),
            trip("invalid", "2026-12-17", "planned"),
        ], now: now)
        XCTAssertEqual(rows.map(\.id), ["first", "second"])
        XCTAssertEqual(rows.first?.packingCount, 0)
        XCTAssertEqual(rows.first?.remaining.count, TripPreparation.allCases.count)
    }
}

extension TripReadinessTests {
    func testOverlapUsesExactInstantsAndIgnoresIncompleteOrNonPlannedIntervals() throws {
        func trip(_ id: String, _ start: String, _ end: String? = nil, status: String = "planned") throws -> OwnRecord {
            var fields = ["starts": start, "journey_status": status]
            if let end { fields["ends"] = end }
            guard case .loaded(let rows) = RecordsOutcome.from(["records": [["id": id, "title": id, "date": "2026-12-17",
                "version": 1, "fields": fields]]]) else { throw AtlasError.core(code: "invalid_request") }
            return try XCTUnwrap(rows.first)
        }
        let rows = try [
            trip("a", "2026-12-17T09:00:00Z", "2026-12-17T10:00:00Z"),
            trip("touching", "2026-12-17T11:00:00+01:00", "2026-12-17T12:00:00+01:00"),
            trip("overlap", "2026-12-17T11:00:00+02:00", "2026-12-17T11:30:00+02:00"),
            trip("unknown", "2026-12-17T09:05:00Z"),
            trip("reversed", "2026-12-17T09:20:00Z", "2026-12-17T09:10:00Z"),
            trip("visited", "2026-12-17T09:05:00Z", "2026-12-17T09:55:00Z", status: "visited"),
        ]
        XCTAssertEqual(TripReadiness.overlaps(for: "a", among: rows).map(\.id), ["overlap"])
        XCTAssertTrue(TripReadiness.overlaps(for: "unknown", among: rows).isEmpty)
    }
}
