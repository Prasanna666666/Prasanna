import CoreGraphics
import Foundation
import XCTest
@testable import AtlasKit

final class IngredientPhotoTests: XCTestCase {
    func testOCRTextIsPreparedForOwnerReviewWithoutSilentTruncation() throws {
        XCTAssertEqual(try IngredientPhoto.transcript(["  Salt, flour,", "milk  "]), "Salt, flour,\nmilk")
        XCTAssertThrowsError(try IngredientPhoto.transcript([" "]))
        XCTAssertThrowsError(try IngredientPhoto.transcript([String(repeating: "x", count: 2_001)]))
    }
    func testPageTextHasItsOwnBoundAndNeverSilentlyTruncates() throws {
        let text = String(repeating: "à", count: 12_000)
        XCTAssertEqual(try IngredientPhoto.transcript([text], characterLimit: 12_000), text)
        XCTAssertThrowsError(try IngredientPhoto.transcript([text + "b"], characterLimit: 12_000))
        XCTAssertThrowsError(try IngredientPhoto.transcript([text]))
    }

    func testPDFPreviewRejectsNonexistentPageBeforeRecognition() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString).appendingPathExtension("pdf")
        defer { try? FileManager.default.removeItem(at: url) }
        var mediaBox = CGRect(x: 0, y: 0, width: 120, height: 160)
        guard let context = CGContext(url as CFURL, mediaBox: &mediaBox, nil) else { return XCTFail() }
        context.beginPDFPage(nil)
        context.endPDFPage()
        context.closePDF()
        XCTAssertThrowsError(try IngredientPhoto.previewPDFPage(url, pageNumber: 2)) {
            guard case .some(.missingPage) = $0 as? IngredientPhoto.Failure else { return XCTFail("Expected page range refusal") }
        }
    }

    func testScanSnapshotKeepsExactlyTheSelectedPdfBytesAcrossPageReviews() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        let url = folder.appendingPathComponent("selected.pdf")
        func write(_ file: URL, pages: Int) throws {
            var box = CGRect(x: 0, y: 0, width: 120, height: 160)
            let context = try XCTUnwrap(CGContext(file as CFURL, mediaBox: &box, nil))
            for _ in 0..<pages { context.beginPDFPage(nil); context.endPDFPage() }
            context.closePDF()
        }
        try write(url, pages: 1)
        let exactlySelected = try IngredientPhoto.ScanSnapshot(url)
        XCTAssertTrue(exactlySelected.isPDF)
        try FileManager.default.removeItem(at: url)
        try write(url, pages: 2)
        XCTAssertThrowsError(try exactlySelected.read(page: 2, language: nil)) {
            guard case .some(.missingPage) = $0 as? IngredientPhoto.Failure else { return XCTFail("The first selection must still be a one-page file") }
        }
        let alias = folder.appendingPathComponent("alias.pdf")
        try FileManager.default.createSymbolicLink(at: alias, withDestinationURL: url)
        XCTAssertThrowsError(try IngredientPhoto.ScanSnapshot(alias))
    }

    func testScanPreservesRegionsAndOnlyCallsOutLowConfidenceLines() {
        let region = CGRect(x: 0.1, y: 0.2, width: 0.3, height: 0.1)
        let lines: [IngredientPhoto.Line] = [.init(text: "Salt", confidence: 0.9, region: region),
                                             .init(text: "Milk", confidence: 0.4, region: region)]
        let scan = IngredientPhoto.Scan(text: "Salt\nMilk", lines: lines)
        XCTAssertEqual(scan.reviewLineNumbers, [2])
        XCTAssertEqual(scan.lines[1].region, region)
    }

    func testVisionBoundsBecomeUpperLeftDisplayBoundsAndAreClipped() throws {
        let size = CGSize(width: 200, height: 100)
        let region = try XCTUnwrap(IngredientPhoto.displayRegion(CGRect(x: -0.125, y: 0.5, width: 0.375, height: 0.25), in: size))
        XCTAssertEqual(region, CGRect(x: 0, y: 25, width: 50, height: 25))
        XCTAssertNil(IngredientPhoto.displayRegion(CGRect(x: 2, y: 2, width: 1, height: 1), in: size))
    }
}

extension IngredientPhotoTests {
    func testVisualTopicsKeepHighestDistinctCandidatesAndDeclineWeakOrInvalidLabels() {
        let topics = IngredientPhoto.visualTopics([
            ("landscape", 0.60), ("LandScape", 0.87), ("weak", 0.1), ("", 1),
            ("invalid\nlabel", 0.99), ("nan", .nan), ("Trees", 0.49), ("above-range", 10)
        ])
        XCTAssertEqual(topics.map(\.id), ["LandScape", "Trees"])
        XCTAssertEqual(IngredientPhoto.visualTopics((0..<20).map { ("topic \($0)", 0.6) }).count, 5)
    }
}
