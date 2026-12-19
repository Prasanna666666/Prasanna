import Foundation
import XCTest
@testable import AtlasKit

final class ApplicationFollowUpTests: XCTestCase {
    func testApplicationQueueUsesLocalDateAndDoesNotIncludeClosedOrInvalidRows() throws {
        func row(_ id: String, _ stage: String, _ due: String, _ status: String = "open") -> OwnRecord {
            OwnRecord(id: id, title: id, date: "", version: 1, fields: [
                "application_stage": stage, "due_on": due, "status": status
            ])
        }
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-17T23:30:00Z"))
        let zone = try XCTUnwrap(TimeZone(identifier: "Europe/Amsterdam"))
        let rows = [
            row("future", "interview", "2026-12-19"), row("past", "applied", "2026-12-17"),
            row("today", "saved", "2026-12-18"), row("closed", "closed", "2026-12-18"),
            row("project", "", "2026-12-18"), row("bad", "offer", "2026-02-30"),
            row("resolved", "applied", "2026-12-18", "resolved")
        ]
        let queue = ApplicationFollowUps.due(rows, now: now, zone: zone)
        XCTAssertEqual(queue.map(\.id), ["past", "today", "future"])
        XCTAssertEqual(queue.map(\.timing), [.overdue, .today, .upcoming])
        let utc = try XCTUnwrap(TimeZone(secondsFromGMT: 0))
        XCTAssertEqual(ApplicationFollowUps.due(rows, now: now, zone: utc).first?.timing, .today)
    }
}
