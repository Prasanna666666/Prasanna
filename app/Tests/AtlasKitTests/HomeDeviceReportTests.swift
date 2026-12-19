import Foundation
import XCTest
@testable import AtlasKit

final class HomeDeviceReportTests: XCTestCase {
    func testThermostatChangeBindsBothTemperaturesToVersionAndDisallowsLateUse() throws {
        let report = try HomeDeviceReport.parse(["state": "available", "devices": [
            ["id": "living", "version": "v4", "mode": "heating", "target_tenths_c": 190,
             "observed_at": "2026-12-17T17:00:00Z", "can_change": true],
        ]])
        let device = try XCTUnwrap(report.devices.first)
        let snapshot = device.observedAt
        let allowed = device.payload(target: 215, now: snapshot.addingTimeInterval(299))
        XCTAssertEqual(allowed?["version"] as? String, "v4")
        XCTAssertEqual(allowed?["expected_tenths_c"] as? Int, 190)
        XCTAssertEqual(allowed?["target_tenths_c"] as? Int, 215)
        XCTAssertNil(device.payload(target: 215, now: snapshot.addingTimeInterval(301)))
        XCTAssertNil(device.payload(target: 190, now: snapshot))
        XCTAssertNil(device.payload(target: 450, now: snapshot))
    }
}
