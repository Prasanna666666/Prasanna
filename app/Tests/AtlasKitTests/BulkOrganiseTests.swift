import XCTest
@testable import AtlasKit

final class BulkOrganiseTests: XCTestCase {
    func testOrganisePreviewMustAgreeOnFieldValueAndSelection() throws {
        let reply: [String: Any] = ["preview_id": "p1", "set_digest": "proof", "domain": "inventory",
            "kind": "set_field", "field": "location", "count": 1,
            "items": [["id": "i1", "title": "Monitor", "before": "Study", "after": "Hall"]]]
        let preview = try XCTUnwrap(BulkPreview.from(reply))
        XCTAssertTrue(preview.matches(domain: .inventory, kind: .setField, selected: ["i1"],
                                      change: ["field": "location", "value": "Hall"]))
        XCTAssertFalse(preview.matches(domain: .inventory, kind: .setField, selected: ["i1"],
                                       change: ["field": "category", "value": "Hall"]))
        XCTAssertFalse(preview.matches(domain: .inventory, kind: .setField, selected: ["i1"],
                                       change: ["field": "location", "value": "Kitchen"]))
    }
}
