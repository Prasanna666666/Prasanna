import Foundation
import XCTest
@testable import AtlasKit

final class BannerPlannerTests: XCTestCase {
    func testKeepsOnlyEnabledUnreadNewMaterialAndNeverIncludesTheRecordID() {
        let now = ISO8601DateFormatter().date(from: "2026-12-14T23:00:00Z")!
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        let seen = KeptNotification(id: "seen", kind: "storage_pressure", recordID: "private-fixture", urgent: true, unread: true, date: now)
        let normal = KeptNotification(id: "normal", kind: "bill_due", recordID: "private-fixture", urgent: false, unread: true, date: now)
        let retired = KeptNotification(id: "read", kind: "bill_due", recordID: "private-fixture", urgent: true, unread: false, date: now)
        let fresh = KeptNotification(id: "fresh", kind: "storage_pressure", recordID: "private-fixture", urgent: true, unread: true, date: now)
        let muted = KeptNotification(id: "muted", kind: "calendar_conflict", recordID: "private-fixture", urgent: true, unread: true, date: now)
        let flags = [NotificationCategorySwitch(id: "storage_pressure", on: true), .init(id: "bill_due", on: true), .init(id: "calendar_conflict", on: false)]
        let result = NotificationPlanner.banners(for: [seen, normal, retired, fresh, muted], categories: flags, alreadyNotified: ["seen"],
                                                 enabled: true, now: now, since: now.addingTimeInterval(-1), calendar: calendar)
        XCTAssertEqual(result.map(\.id), ["fresh"])
        XCTAssertEqual(result.first?.body, NotificationPlanner.genericBody)
    }
}
