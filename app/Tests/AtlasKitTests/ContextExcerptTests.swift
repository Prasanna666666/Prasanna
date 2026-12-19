import AtlasKit
import XCTest

final class ContextExcerptTests: XCTestCase {
    func testFileQuestionUsesTheLocalEvidenceRouteBudget() {
        XCTAssertEqual(ContextExcerpt.reviewQuestion(" What does this invoice say? "), "What does this invoice say?")
        XCTAssertEqual(ContextExcerpt.reviewQuestion("Café €175.50?"), "Café €175.50?")
        XCTAssertNil(ContextExcerpt.reviewQuestion("line 1\nline 2"))
        XCTAssertNil(ContextExcerpt.reviewQuestion("hello\u{202e}world"))
        XCTAssertNil(ContextExcerpt.reviewQuestion(String(repeating: "a", count: 401)))
    }

    func testQuoteLocationIsLiteralAndOmitsAmbiguousMatches() {
        XCTAssertEqual(ContextExcerpt.uniqueQuoteLine("710.25 euro", in: "Header\r\nDate\rAmount 710.25 euro"), 3)
        XCTAssertNil(ContextExcerpt.uniqueQuoteLine("710.25 euro", in: "710.25 euro\n710.25 euro"))
        XCTAssertNil(ContextExcerpt.uniqueQuoteLine("aa", in: "aaa"))
        XCTAssertNil(ContextExcerpt.uniqueQuoteLine("709 euro", in: "710 euro"))
    }

    func testLiteralPreviewLookupKeepsExactOriginalLinesAndLimitsResults() {
        let lines = "Other\r\nInvoice 710.25 EURO\r\nInvoice 710.25 euros"
        let matches = ContextExcerpt.literalMatches("710.25 euro", in: lines)
        XCTAssertEqual(matches.map(\.line), [2, 3])
        XCTAssertEqual(matches.map(\.text), ["Invoice 710.25 EURO", "Invoice 710.25 euros"])
        XCTAssertTrue(ContextExcerpt.literalMatches("710,25 euro", in: lines).isEmpty)
        XCTAssertEqual(ContextExcerpt.literalMatches("a", in: String(repeating: "a\n", count: 10)).count, 6)
    }

    func testIntentDoesNotClaimArbitraryPrompts() {
        XCTAssertTrue(ContextExcerpt.isRequest(" Summarize what I’m looking at? "))
        XCTAssertFalse(ContextExcerpt.isRequest("Summarise what I am looking at and email it"))
        XCTAssertFalse(ContextExcerpt.isRequest("Summarise my mail"))
    }

    func testOnlyReviewedLinesAndOriginalOrderAreShown() {
        let rows = ContextExcerpt.highlights("Heading\r\n\r\nFirst\r\nFirst\r\nLast")
        XCTAssertEqual(rows.map(\.line), [1, 3, 5])
        XCTAssertEqual(rows.map(\.text), ["Heading", "First", "Last"])
    }

    func testReadsAcrossTextAndBoundsBytesAndDisplay() {
        let numbered = (1...10).map { "Line \($0)" }.joined(separator: "\n")
        XCTAssertEqual(ContextExcerpt.highlights(numbered).map(\.line), [1, 4, 7, 10])
        XCTAssertEqual(ContextExcerpt.highlights(String(repeating: "é", count: 6_001)), [])
        let excerpt = ContextExcerpt.highlights(String(repeating: "x", count: 400)).first
        XCTAssertEqual(excerpt?.text.count, 320)
        XCTAssertEqual(excerpt?.shortened, true)
    }
    func testOnePlainTextSelectionOnlyAndExplicitSummaryPoints() {
        XCTAssertNil(ContextExcerpt.acceptSelection(["one", "two"]))
        XCTAssertNil(ContextExcerpt.acceptSelection([" "]))
        XCTAssertNil(ContextExcerpt.acceptSelection(["prefix\0suffix"]))
        XCTAssertNil(ContextExcerpt.acceptSelection([String(repeating: "é", count: 6_001)]))
        XCTAssertEqual(ContextExcerpt.acceptSelection(["selected"]), "selected")
        let excerpt = "Opening\nFiller\nDecision: postpone\nDetail\nAnother detail\nClosing"
        XCTAssertTrue(ContextExcerpt.highlights(excerpt).contains { $0.line == 3 && $0.text == "Decision: postpone" })
    }
}
