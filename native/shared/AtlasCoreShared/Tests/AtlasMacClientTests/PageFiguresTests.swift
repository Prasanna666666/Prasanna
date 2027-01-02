import AtlasMacClient
import Foundation
import XCTest

/// The figures and dates the pages read from the Core's text, and the live steps of an answer in plain words.
final class PageFiguresTests: XCTestCase {
    func testNumbersAreReadForSizingOnly() {
        XCTAssertEqual(PageFigures.number("EUR 2,068.34"), 2068.34)
        XCTAssertEqual(PageFigures.number("8.6 on 2026-12-28"), 8.6)
        XCTAssertEqual(PageFigures.number("Paid 40."), 40)
        XCTAssertNil(PageFigures.number("no figure"))
    }

    func testDatesAreShortAndOtherWordsAreKept() {
        XCTAssertEqual(PageFigures.shortDate("2026-12"), "Dec")
        XCTAssertEqual(PageFigures.shortDate("2026-12-26"), "26 Dec")
        XCTAssertEqual(PageFigures.shortDate("2026-13"), "2026-13")
        XCTAssertEqual(PageFigures.shortDate("Groceries"), "Groceries")
        XCTAssertEqual(PageFigures.plainDates("up 8% on 2026-11"), "up 8% on Nov")
    }

    func testNamesAndReadings() {
        XCTAssertEqual(PageFigures.fileTitle("Home insurance 2027.txt"), "Home insurance 2027")
        XCTAssertEqual(PageFigures.fileType("Lease.pdf"), "PDF")
        XCTAssertEqual(PageFigures.measure("resting heart rate (bpm)").name, "Resting heart rate")
        XCTAssertEqual(PageFigures.measure("resting heart rate (bpm)").unit, "bpm")
        XCTAssertEqual(PageFigures.reading("58 on 2026-12-28").value, "58")
        XCTAssertEqual(PageFigures.reading("58 on 2026-12-28").day, "28 Dec")
    }

    func testTheLiveLineSaysExactlyWhatIsHappening() throws {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let running = try decoder.decode(TaskWork.self, from: Data(#"{"steps":[{"kind":"search","done":true,"source_type":"documents","query":"rent","found":3},{"kind":"read","done":false,"source_type":"documents","title":"Lease"}]}"#.utf8))
        XCTAssertEqual(running.now, "Reading Lease")
        XCTAssertEqual(running.steps[0].words, "Searched documents for “rent” · 3 found")
        XCTAssertEqual(running.summary, "Read 1 item")
        XCTAssertEqual(try decoder.decode(TaskWork.self, from: Data(#"{"steps":[]}"#.utf8)).now, "Thinking")
    }
}
