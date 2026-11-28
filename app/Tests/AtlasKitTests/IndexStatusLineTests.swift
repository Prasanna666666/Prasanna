import XCTest
@testable import AtlasKit

final class IndexStatusLineTests: XCTestCase {
    func testANearlyFullDiskIsSaidPlainlyWithWhatStillWorks() {
        let line = IndexStatusLine.text(["state": "building", "indexed": 40, "total": 90, "paused": "disk_pressure"])
        XCTAssertTrue(line.hasPrefix("Read 40 of 90."))
        XCTAssertTrue(line.contains("nearly out of space"))
        XCTAssertTrue(line.contains("still be searched"))
        XCTAssertFalse(line.contains("disk_pressure"))
    }

    func testEveryStateIsInPlainWordsAndNoCodeIsShown() {
        XCTAssertEqual(IndexStatusLine.text(["state": "idle", "indexed": 3, "total": 3]), "Read 3 of 3. Up to date.")
        XCTAssertEqual(IndexStatusLine.text(["state": "building", "indexed": 1, "total": 3, "paused": NSNull()]), "Read 1 of 3. Still reading your sources.")
        XCTAssertEqual(IndexStatusLine.text(["state": "needs_attention", "indexed": 2, "total": 3]), "Read 2 of 3. Some items could not be read.")
        XCTAssertEqual(IndexStatusLine.text(["state": "something_new", "indexed": 2, "total": NSNull()]), "Read 2.")
        for state in ["idle", "building", "rebuilding", "needs_attention"] {
            XCTAssertFalse(IndexStatusLine.text(["state": state, "indexed": 0, "total": 0]).contains(state))
        }
    }
}
