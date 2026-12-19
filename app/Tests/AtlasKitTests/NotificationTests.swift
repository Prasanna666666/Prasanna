import XCTest
@testable import AtlasKit

final class NotificationTests: XCTestCase {
    private func attention(_ key: String, _ t: TimeInterval = 1) -> ActivityItem {
        ActivityItem(id: "a-" + key, kind: .risk, title: "Two events overlap", detail: "“Dentist” overlaps “Team call”", date: Date(timeIntervalSince1970: t), needsAttention: true, dedupeKey: key)
    }

    func testNothingIsNotifiedUnlessTheOwnerTurnedNotificationsOn() {
        XCTAssertTrue(NotificationPlanner.plans(for: [attention("k1")], alreadyNotified: [], enabled: false).isEmpty)
        XCTAssertEqual(NotificationPlanner.plans(for: [attention("k1")], alreadyNotified: [], enabled: true).count, 1)
    }

    func testANotificationCarriesNoPrivateContent() {
        let plan = NotificationPlanner.plans(for: [attention("k1")], alreadyNotified: [], enabled: true)[0]
        XCTAssertEqual(plan.title, "Atlas")
        XCTAssertFalse(plan.body.contains("Dentist"))
        XCTAssertFalse(plan.body.contains("Team call"))
        XCTAssertEqual(plan.body, NotificationPlanner.genericBody)
    }

    func testAnEventIsNotifiedOnceAndOnlyMaterialItemsCount() {
        let plans = NotificationPlanner.plans(for: [attention("k1"), attention("k1", 5)], alreadyNotified: [], enabled: true)
        XCTAssertEqual(plans.map { $0.id }, ["k1"])
        XCTAssertTrue(NotificationPlanner.plans(for: [attention("k1")], alreadyNotified: ["k1"], enabled: true).isEmpty)
        let routine = ActivityItem(id: "t", kind: .task, title: "q", detail: "", date: Date(), needsAttention: false)
        XCTAssertTrue(NotificationPlanner.plans(for: [routine], alreadyNotified: [], enabled: true).isEmpty)
    }

    func testKeptNotificationsFromTheCoreAreShownInPlainWordsWithTheirReadState() {
        let response: [String: Any] = [
            "notifications": [
                ["id": "n0123456789", "kind": "calendar_conflict", "record_id": "e2", "priority": "normal", "suggested_action": NSNull(), "at": "2026-11-20T12:00:00+00:00", "state": "unread"],
                ["id": "n9876543210", "kind": "bill_due", "record_id": "tx-1", "priority": "urgent", "suggested_action": "finance.review_bill", "at": "2026-11-20T11:00:00+00:00", "state": "read"],
                ["id": "n5555555555", "kind": "lottery_win", "record_id": "x", "priority": "normal", "suggested_action": NSNull(), "at": "2026-11-20T11:00:00+00:00", "state": "unread"],
            ],
            "categories": [["category": "bill_due", "on": false], ["category": "calendar_conflict", "on": true], ["category": "unknown", "on": true]],
        ]
        guard let parsed = KeptNotifications.from(response) else { return XCTFail("not parsed") }
        XCTAssertEqual(parsed.items.map { $0.title }, ["Two events overlap", "A bill is due soon"])  // an unknown kind is never shown as a code
        XCTAssertEqual(parsed.items.map { $0.stateLine }, ["Not read yet", "Urgent. Read"])
        XCTAssertEqual(parsed.items.map { $0.activityItem.needsAttention }, [true, false])
        XCTAssertEqual(parsed.categories.map { $0.label }, ["Bills that are due soon", "Events that overlap"])
        XCTAssertEqual(parsed.categories.map { $0.on }, [false, true])
        XCTAssertNil(KeptNotifications.from(["notifications": []]))
    }

    func testABriefingAndAWatchedSourceChangeAreShownInPlainWordsWithoutContent() {
        let response: [String: Any] = [
            "notifications": [
                ["id": "n1111111111", "kind": "briefing_ready", "record_id": "b0123456789abcdef", "priority": "normal", "suggested_action": NSNull(), "at": "2026-11-20T07:30:00+00:00", "state": "unread"],
                ["id": "n2222222222", "kind": "source_changed", "record_id": "documents", "priority": "normal", "suggested_action": NSNull(), "at": "2026-11-20T07:00:00+00:00", "state": "unread"],
            ],
            "categories": [["category": "briefing_ready", "on": true], ["category": "source_changed", "on": false]],
        ]
        guard let parsed = KeptNotifications.from(response) else { return XCTFail("not parsed") }
        XCTAssertEqual(parsed.items.map { $0.title }, ["Your briefing is ready", "Something changed in a source you watch"])
        XCTAssertFalse(parsed.items.contains { $0.title.contains("briefing_ready") || $0.title.contains("documents") })
        XCTAssertEqual(parsed.categories.map { $0.label }, ["Your scheduled briefing", "Changes in the sources you watch"])
    }

    func testABurstIsLimitedSoAtlasNeverBecomesNoisy() {
        let many = (1...10).map { attention("k\($0)", TimeInterval($0)) }
        XCTAssertEqual(NotificationPlanner.plans(for: many, alreadyNotified: [], enabled: true).count, NotificationPlanner.maxPerRound)
    }
}

final class HomeSignalTests: XCTestCase {
    func testOneSignalPrioritizesOnlyConfirmedAttentionAndUsesReviewDestinations() throws {
        let critical = try XCTUnwrap(ActivityItem.fromAttention([
            "key": "storage_pressure:critical:2026-12-18", "title": "", "kind": "storage_pressure", "record_id": "critical",
        ], now: .now))
        let dates = try XCTUnwrap(PaperworkDeadlineCounts(["overdue": 2, "today": 1, "next_seven_days": 4]))
        XCTAssertEqual(HomeSignal.choose(attention: [critical], paperwork: dates, pendingApprovals: 2)?.destination, .settings)
        XCTAssertEqual(HomeSignal.choose(attention: [], paperwork: dates, pendingApprovals: 2)?.kind, .overdue)
        XCTAssertEqual(HomeSignal.choose(attention: [], paperwork: nil, pendingApprovals: 2)?.destination, .activity)
        let upcoming = try XCTUnwrap(PaperworkDeadlineCounts(["overdue": 0, "today": 0, "next_seven_days": 4]))
        XCTAssertNil(HomeSignal.choose(attention: [], paperwork: upcoming, pendingApprovals: 0))
        XCTAssertNil(HomeSignal.choose(attention: [], paperwork: nil, pendingApprovals: nil))
    }
}
