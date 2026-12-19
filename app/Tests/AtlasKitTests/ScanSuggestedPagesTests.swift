import XCTest
@testable import AtlasKit

final class ScanSuggestedPagesTests: XCTestCase {
    func testOnlyTheFirstThreeUniqueValidSuggestedPagesAreProcessedInOrder() {
        XCTAssertEqual(IngredientPhoto.suggestedPDFPages([0, 7, 7, -1, 2, 10000, 5, 6]), [7, 2, 5])
        XCTAssertEqual(IngredientPhoto.suggestedPDFPages([0, -4, 10000]), [])
        XCTAssertEqual(IngredientPhoto.suggestedPDFPages([9999, 1, 2]), [9999, 1, 2])
    }
}
