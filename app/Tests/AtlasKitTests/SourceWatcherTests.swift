import XCTest
@testable import AtlasKit

final class SourceWatcherTests: XCTestCase {
    func testWatcherSettingsRequireAReceiptForTheSameWatcherAndKeepRevocationVisible() throws {
        let owner = DeviceIdentity.generate()
        let transport = ScriptedTransport()
        let client = CoreClient(transport: transport, signer: owner.signer, clientID: owner.id)
        let response = #"{"watchers":[{"watcher_id":"documents","state":"stopped","stop_reason":"source_revoked","cadence_minutes":30,"daily_budget":4,"polls_today":1,"changes_seen":2}]}"#
        transport.answers["/v1/watchers"] = (200, response)
        let watcher = try XCTUnwrap(client.sourceWatchers().first)
        XCTAssertEqual(watcher.id, "documents")
        XCTAssertEqual(watcher.state, .stopped)
        XCTAssertEqual(watcher.pollsToday, 1)
        XCTAssertEqual(watcher.changesSeen, 2)

        transport.answers["/v1/watchers/settings"] = (200, response)
        XCTAssertThrowsError(try client.updateSourceWatcher("documents", change: .paused(false)))
        XCTAssertThrowsError(try client.updateSourceWatcher("mail", change: .limits(cadenceMinutes: 30, dailyBudget: 4)))
        XCTAssertThrowsError(try client.updateSourceWatcher("documents", change: .limits(cadenceMinutes: 15, dailyBudget: 4)))
        let confirmed = try client.updateSourceWatcher("documents", change: .limits(cadenceMinutes: 30, dailyBudget: 4))
        XCTAssertEqual(confirmed.first?.state, .stopped)
    }
}
