import Foundation
import XCTest
@testable import AtlasKit

final class IngredientCheckTests: XCTestCase {
    func testAResultReportsMatchedVocabularyAndNotSuitability() throws {
        let reply = Data(#"{"state":"review_matches","suitability_confirmed":false,"matches":[{"category":"eggs","terms":["eieren"]}]}"#.utf8)
        let parsed = try JSONDecoder().decode(IngredientCheck.self, from: reply)
        XCTAssertEqual(parsed.matches.first?.category, .eggs)
        XCTAssertEqual(parsed.matches.first?.terms, ["eieren"])
        XCTAssertFalse(parsed.suitabilityConfirmed)
    }
}
