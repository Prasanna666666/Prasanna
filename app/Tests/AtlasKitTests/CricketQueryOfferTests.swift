import XCTest
@testable import AtlasKit

final class CricketQueryOfferTests: XCTestCase {
    func testOfferCopiesOnlyARecognizableLocalCricketDraft() {
        let question = "How many wickets did R Ashwin take in men’s Tests against Australia since 2020?"
        XCTAssertEqual(CricketQueryOffer.draft(" " + question + " "), question)
        XCTAssertNotNil(CricketQueryOffer.draft("When did New Zealand last beat Australia in a Test?"))
        XCTAssertNil(CricketQueryOffer.draft("What are the results of my last lab tests?"))
        XCTAssertNil(CricketQueryOffer.draft("See my men’s Test\nnotes about wickets"))
        XCTAssertNil(CricketQueryOffer.draft(String(repeating: "a", count: 220) + " men's tests against Australia"))
    }
}
