import AtlasKit
import XCTest

final class AttachmentPreviewFindTests: XCTestCase {
    func testMatchesOriginalTextAcrossCaseAndAccentsWithoutTreatingTextAsMarkup() {
        let text = "Other line\n<private> CAFÉ: 49 EUR\nAnother line"
        XCTAssertEqual(AttachmentPreviewFind.find("  cafe  ", in: text), .matches(["<private> CAFÉ: 49 EUR"], more: false))
        XCTAssertEqual(AttachmentPreviewFind.find("missing", in: text), .matches([], more: false))
        XCTAssertEqual(AttachmentPreviewFind.find(" ", in: text), .noQuery)
    }

    func testMatchesAndContextStayBounded() {
        let prefix = String(repeating: "α", count: 100)
        let text = Array(repeating: prefix + "match" + prefix, count: 21).joined(separator: "\n")
        let excerpt = "…" + String(prefix.prefix(60)) + "match" + String(prefix.prefix(60)) + "…"
        XCTAssertEqual(AttachmentPreviewFind.find("match", in: text), .matches(Array(repeating: excerpt, count: 20), more: true))
        XCTAssertEqual(AttachmentPreviewFind.find(String(repeating: "x", count: 121), in: "x"), .queryTooLong)
        XCTAssertEqual(AttachmentPreviewFind.find("x", in: String(repeating: "x", count: 100_001)), .previewTooLong)
    }

    func testScanSearchKeepsOriginalLinePositionsAndHonestBounds() {
        let lines = ["Earlier line", "Facturé au total 19.00", "A different line", "FACTURÉ original"]
        XCTAssertEqual(AttachmentPreviewFind.scanLineMatches(" facture ", lines: lines), .matches([1, 3], more: false))
        XCTAssertEqual(AttachmentPreviewFind.scanLineMatches("unknown", lines: lines), .matches([], more: false))
        XCTAssertEqual(AttachmentPreviewFind.scanLineMatches("a", lines: Array(repeating: "a", count: 21)),
                       .matches(Array(0..<20), more: true))
        XCTAssertEqual(AttachmentPreviewFind.scanLineMatches(String(repeating: "a", count: 121), lines: lines), .queryTooLong)
    }

}
