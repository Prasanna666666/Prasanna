import XCTest
@testable import AtlasKit

final class SelectedMailAttachmentTests: XCTestCase {
    func testChoiceAndPreviewBindToTheExactDisplayedPart() throws {
        let label: [String: Any] = ["path": [1], "name": "receipt.txt"]
        let fixture: [String: Any] = ["ticket": String(repeating: "a", count: 32), "choices": [label], "blocked": 0]
        let review = try SelectedMailAttachmentChoices.decode(fixture)
        let choice = try XCTUnwrap(review.choices.first)
        XCTAssertEqual(choice.path, [1])
        let preview: [String: Any] = ["status": "extracted", "name": "receipt.txt", "text": "Fare 29.50 EUR", "truncated": false]
        XCTAssertEqual(try SelectedMailAttachmentPreview.decode(preview, choice: choice).text, "Fare 29.50 EUR")
        XCTAssertThrowsError(try SelectedMailAttachmentPreview.decode(preview.merging(["name": "other.txt"]) { _, new in new }, choice: choice))
        XCTAssertThrowsError(try SelectedMailAttachmentChoices.decode(fixture.merging(["choices": [label, label]]) { _, new in new }))
        let invalid: [String: Any] = ["path": [1], "name": "../receipt.txt"]
        XCTAssertThrowsError(try SelectedMailAttachmentChoices.decode(fixture.merging(["choices": [invalid]]) { _, new in new }))
        XCTAssertThrowsError(try SelectedMailAttachmentPreview.decode(preview.merging(["truncated": true]) { _, new in new }, choice: choice))
    }
}
