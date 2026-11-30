import Foundation
import XCTest
@testable import AtlasKit

final class BriefingScheduleTests: XCTestCase {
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
