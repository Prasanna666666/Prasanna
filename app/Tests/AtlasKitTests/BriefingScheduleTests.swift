import Foundation
import XCTest
@testable import AtlasKit

final class BriefingScheduleTests: XCTestCase {
    func testBriefingDropsDetailsFromWithdrawnAndUnavailableSections() throws {
        let personalItem = ["id": "i1", "title": "Synthetic private event", "priority": "urgent"]
        let sections: [[String: Any]] = [
            ["area": "deadlines", "state": "not_permitted", "items": [personalItem]],
            ["area": "weather", "state": "unavailable", "reason": "network_off", "items": [personalItem]],
            ["area": "attention", "state": "ready", "items": [["id": "i2", "title": "Synthetic overlap", "priority": "urgent"]]],
        ]
        let response: [String: Any] = ["latest": ["generated_at": "2026-12-07T07:15:00+00:00", "sections": sections]]
        let briefing = try XCTUnwrap(Briefing.decodeLatest(response))
        XCTAssertEqual(briefing.sections.map { $0.items.map(\.title) }, [[], [], ["Synthetic overlap"]])
        XCTAssertEqual(briefing.sections[0].notice, "Source access is off.")
        XCTAssertTrue(try XCTUnwrap(briefing.sections[2].items.first).urgent)
        XCTAssertNil(try Briefing.decodeLatest(["latest": NSNull()]))
    }

    func testBriefingScheduleRequiresTheCoreToConfirmTheSelectedCadenceAndDay() throws {
        let owner = DeviceIdentity.generate()
        let transport = ScriptedTransport()
        let client = CoreClient(transport: transport, signer: owner.signer, clientID: owner.id)
        let schedule = try XCTUnwrap(BriefingSchedule(cadence: .weekly, hour: 8, minute: 15, weekday: 0))
        let weekly = #"{"schedule":{"cadence":"weekly","hour":8,"minute":15,"weekday":0},"next_at":"2026-12-07T07:15:00+00:00","latest":null}"#
        let disabled = #"{"schedule":null,"next_at":null,"latest":null}"#
        transport.answers["/v1/briefing"] = (200, disabled)
        XCTAssertNil(try client.briefingSchedule().schedule)

        transport.answers["/v1/briefing/schedule"] = (200, disabled)
        XCTAssertThrowsError(try client.setBriefingSchedule(schedule))
        transport.answers["/v1/briefing/schedule"] = (200, weekly)
        let saved = try client.setBriefingSchedule(schedule)
        XCTAssertEqual(saved.schedule, schedule)
        XCTAssertNotNil(saved.nextAt)

        XCTAssertThrowsError(try client.setBriefingSchedule(nil))
        transport.answers["/v1/briefing/schedule"] = (200, disabled)
        XCTAssertNil(try client.setBriefingSchedule(nil).schedule)
        XCTAssertNil(BriefingSchedule(cadence: .weekly, hour: 8, minute: 15, weekday: nil))
        XCTAssertNil(BriefingSchedule(cadence: .daily, hour: 25, minute: 0, weekday: nil))
    }
}
