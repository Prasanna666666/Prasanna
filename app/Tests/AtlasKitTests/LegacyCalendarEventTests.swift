import Foundation
import XCTest
@testable import AtlasKit

final class LegacyCalendarEventTests: XCTestCase {
    func testReadBackMustMatchTheExactReviewedEventAndCopyHasNoParticipants() throws {
        let digest = String(repeating: "a", count: 64)
        let raw: [String: Any] = ["id": 13, "database_sha256": digest, "title": "Synthetic match",
                                  "starts": "2026-06-22T18:00:00+02:00", "ends": "2026-06-22T20:00:00+02:00", "group": "sports"]
        let data = try JSONSerialization.data(withJSONObject: raw)
        let expected = try JSONDecoder().decode(LegacyCalendarEvent.self, from: data)
        XCTAssertEqual(LegacyCalendarEvent.verified(status: 0, data: data, expecting: expected), expected)
        XCTAssertNil(LegacyCalendarEvent.verified(status: 1, data: data, expecting: expected))
        var changed = raw
        changed["starts"] = "2026-06-22T18:00:00+01:00"
        XCTAssertNil(LegacyCalendarEvent.verified(status: 0, data: try JSONSerialization.data(withJSONObject: changed), expecting: expected))
        let fields = expected.copyPayload["fields"] as? [String: String]
        XCTAssertEqual(fields?["starts"], raw["starts"] as? String)
        XCTAssertEqual(fields?["ends"], raw["ends"] as? String)
        XCTAssertNil(fields?["attendees"])
        XCTAssertEqual(expected.copyPayload["id"] as? String, "legacy-event-" + digest + "-13")
    }
}
