import XCTest
@testable import AtlasKit

final class StorageTests: XCTestCase {
    private func report(_ pressure: String, free: Int, doing: [String], overBudget: Bool = false) -> [String: Any] {
        [
            "pressure": pressure, "free_bytes": free, "total_bytes": 1_000_000_000_000,
            "categories": [["category": "indexes", "bytes": 3_400_000_000], ["category": "tasks", "bytes": 12_000_000], ["category": "models", "bytes": 8_000_000_000],
                           ["category": "something_new", "bytes": 5]],
            "doing": doing, "never": ["delete_original", "delete_task", "delete_grant", "delete_backup"], "budget_bytes": NSNull(), "over_budget": overBudget,
        ]
    }

    private func allText(_ view: StorageView) -> String {
        ([view.headline, view.never] + view.doing + view.rows.flatMap { [$0.label, $0.size] }).joined(separator: " ")
    }

    func testRoomIsSaidPlainlyWithSizesByCategoryLargestFirst() throws {
        let view = try XCTUnwrap(StorageSummary.view(report("ok", free: 500_000_000_000, doing: [])))
        XCTAssertEqual(view.headline, "This Mac has enough free space: 500 GB free of 1000 GB.")
        XCTAssertEqual(view.rows, [.init(label: "Local AI model", size: "8.0 GB"), .init(label: "Search index (can be rebuilt)", size: "3.4 GB"),
                                   .init(label: "Questions and tasks", size: "12 MB")])  // a category this app does not know is left out, never shown as its code
        XCTAssertEqual(view.doing, [])
        XCTAssertFalse(view.needsAttention)
        XCTAssertEqual(view.never, StorageSummary.never)
    }

    func testCriticalSpaceSaysWhatAtlasPausesAndThatNothingIsDeleted() throws {
        let view = try XCTUnwrap(StorageSummary.view(report("critical", free: 1_000_000_000, doing: ["tell_owner", "pause_cache_rebuilds", "pause_index_growth", "refuse_new_backups_here"], overBudget: true)))
        XCTAssertTrue(view.headline.hasPrefix("This Mac is nearly out of space: 1.0 GB free of 1000 GB."))
        XCTAssertTrue(view.headline.contains("continues on its own"))
        XCTAssertEqual(view.doing.count, 4)  // three pauses and the budget; telling the owner is this view itself
        XCTAssertTrue(view.doing.contains { $0.contains("can still be searched") })
        XCTAssertEqual(view.doing.last, StorageSummary.overBudget)
        XCTAssertTrue(view.never.contains("never deletes your originals"))
        XCTAssertTrue(view.needsAttention)
    }

    func testNoCodeIsEverShown() throws {
        for (pressure, doing) in [("ok", [String]()), ("low", ["tell_owner", "pause_cache_rebuilds", "defer_new_backups_to_other_volume"]),
                                  ("critical", ["tell_owner", "pause_cache_rebuilds", "pause_index_growth", "refuse_new_backups_here", "made_up_action"])] {
            let text = allText(try XCTUnwrap(StorageSummary.view(report(pressure, free: 1_000_000_000, doing: doing))))
            XCTAssertFalse(text.contains("_"), "a code is shown for \(pressure)")  // every code the Core sends has an underscore or is a level
            XCTAssertFalse(text.contains("indexes") || text.contains("critical"), pressure)
        }
        XCTAssertNil(StorageSummary.view(["pressure": "very_low", "free_bytes": 1, "total_bytes": 2]))  // a level this app does not know is not guessed
        XCTAssertNil(StorageSummary.view([:]))
    }

    func testSizesAreTheSameOnEveryMac() {
        XCTAssertEqual(StorageSummary.size(0), "less than 1 MB")
        XCTAssertEqual(StorageSummary.size(999_999), "less than 1 MB")
        XCTAssertEqual(StorageSummary.size(250_400_000), "250 MB")
        XCTAssertEqual(StorageSummary.size(12_345_000_000), "12.3 GB")
        XCTAssertEqual(StorageSummary.size(245_000_000_000), "245 GB")
    }

    func testTheContentFreeStorageAttentionItemIsWordedByTheAppAndNotifiedGenerically() throws {
        let now = Date(timeIntervalSince1970: 0)
        let raw: [String: Any] = ["kind": "storage_pressure", "record_id": "critical", "title": "", "priority": "urgent", "key": "storage_pressure:critical:2026-11-02"]
        let item = try XCTUnwrap(ActivityItem.fromAttention(raw, now: now))
        XCTAssertEqual(item.title, "This Mac is nearly out of space")
        XCTAssertTrue(item.detail.contains("Nothing was deleted"))
        XCTAssertTrue(item.needsAttention)
        XCTAssertFalse(item.title.contains("storage_pressure") || item.detail.contains("critical"))
        let low = try XCTUnwrap(ActivityItem.fromAttention(raw.merging(["record_id": "low", "key": "storage_pressure:low:2026-11-02"]) { $1 }, now: now))
        XCTAssertEqual(low.title, "This Mac is running low on space")
        let plans = NotificationPlanner.plans(for: [item], alreadyNotified: [], enabled: true)
        XCTAssertEqual(plans, [NotificationPlan(id: "storage_pressure:critical:2026-11-02", title: "Atlas", body: NotificationPlanner.genericBody)])
    }
    func testRebuildShowsTheDerivedSizeAndCannotBeQueuedTwice() throws {
        var raw = report("low", free: 500_000_000, doing: [])
        raw["index_rebuilds"] = [["source_type": "mail", "state": "queued", "bytes": 300_000_000]]
        let view = try XCTUnwrap(StorageSummary.view(raw))
        let mail = try XCTUnwrap(view.rebuilds.first)
        XCTAssertEqual(mail.id, "mail")
        XCTAssertEqual(mail.size, "300 MB")
        XCTAssertFalse(mail.canQueue)
        XCTAssertTrue(mail.line.contains("waits"))
    }

}
