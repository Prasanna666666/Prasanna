import XCTest
@testable import AtlasKit

final class SourceAccessHistoryTests: XCTestCase {
    func testOwnerAndSystemWithdrawalAreDisplayedDifferently() throws {
        let when = "2026-12-14T19:00:00+00:00"
        let snapshot: [String: Any] = ["has_earlier": false, "entries": [
            ["id": 2, "at": when, "source_type": "mail", "event": "system_withdrawal"],
            ["id": 1, "at": when, "source_type": "documents", "event": "withdrawn"],
        ]]
        let history = try SourceAccessHistory.decode(snapshot)
        XCTAssertEqual(history.entries.map(\.label), ["macOS withdrew access", "You turned access off"])
        XCTAssertEqual(history.entries.map(\.source), ["Mail", "Documents"])
    }
}
