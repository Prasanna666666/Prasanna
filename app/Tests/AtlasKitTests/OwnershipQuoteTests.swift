import XCTest
@testable import AtlasKit

final class OwnershipQuoteTests: XCTestCase {
    func testExactCostAndUnknownHandling() throws {
        var quote = OwnershipQuote()
        quote.price = "123,45"
        quote.extraCost = "5.01"
        XCTAssertNil(try quote.netCost(in: .eur))
        quote.resaleCredit = "10.10"
        XCTAssertEqual(try quote.netCost(in: .eur), 11_836)
        XCTAssertThrowsError(try quote.netCost(in: .jpy))
        quote.resaleCredit = "200"
        XCTAssertEqual(try quote.netCost(in: .eur), -7_154)
        XCTAssertEqual(OwnershipQuote.Comparison(first: nil, second: 1), .incomplete)
        XCTAssertEqual(OwnershipQuote.Comparison(first: 30, second: 21), .secondLower(9))
        XCTAssertEqual(OwnershipQuote.Comparison(first: -1, second: 1), .firstLower(2))
        XCTAssertEqual(OwnershipQuote.Comparison(first: 1, second: 1), .equal)
        XCTAssertEqual(OwnershipQuote.Comparison(first: Int.min, second: Int.max), .incomplete)
        XCTAssertFalse(quote.hasConcern)
        quote.warranty = .concern
        XCTAssertTrue(quote.hasConcern)
        XCTAssertEqual(try quote.netCost(in: .eur), -7_154)
    }
}
