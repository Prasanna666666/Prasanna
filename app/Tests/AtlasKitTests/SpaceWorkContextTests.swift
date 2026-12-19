import Foundation
import XCTest
@testable import AtlasKit

final class SpaceWorkContextTests: XCTestCase {
    func testUnavailableSpacePinDoesNotAcceptPrivateTextOrAStalePointer() throws {
        let pin: [String: Any] = ["item_id": "sp-" + String(repeating: "a", count: 32), "kind": "answer", "available": false]
        XCTAssertFalse(try SpaceSavedWork.decode(pin).available)
        var malformed = pin
        malformed["title"] = "stale private contents"
        XCTAssertThrowsError(try SpaceSavedWork.decode(malformed))
    }

    func testOpenedSpaceRecordMustMatchSelectedVersionAndFields() throws {
        let row: [String: Any] = ["space": "projects", "reference": "project1", "version": 3,
                                   "title": "Synthetic project", "fields": ["due_on": "2027-01-03"]]
        XCTAssertEqual(try SpaceRecordSnippet.decode(row, space: .projects, reference: "project1", version: 3).fields["due_on"], "2027-01-03")
        XCTAssertThrowsError(try SpaceRecordSnippet.decode(row, space: .projects, reference: "project1", version: 2))
        XCTAssertThrowsError(try SpaceRecordSnippet.decode(row, space: .travel, reference: "project1", version: 3))
    }
}
