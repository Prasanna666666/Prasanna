import XCTest
@testable import AtlasKit

final class UnreadableFilesTests: XCTestCase {
    func testIdentifyAcceptsOnlyTheSelectedFilesRelativePath() throws {
        let owner = DeviceIdentity.generate()
        let transport = ScriptedTransport()
        let client = CoreClient(transport: transport, signer: owner.signer, clientID: owner.id)
        let id = "d" + String(repeating: "a", count: 24)
        let other = "d" + String(repeating: "b", count: 24)
        let route = "/v1/index/unreadable/\(id)"
        transport.answers[route] = (200, #"{"file_id":"\#(other)","relative_path":"sample.docx"}"#)
        XCTAssertThrowsError(try client.identifyUnreadableFile(id))
        transport.answers[route] = (200, #"{"file_id":"\#(id)","relative_path":"../sample.docx"}"#)
        XCTAssertThrowsError(try client.identifyUnreadableFile(id))
        transport.answers[route] = (200, #"{"file_id":"\#(id)","relative_path":"archive/sample.docx"}"#)
        XCTAssertEqual(try client.identifyUnreadableFile(id), "archive/sample.docx")
    }

    func testEachUnreadableFileIsSaidInPlainWordsAndNoCodeIsShown() {
        let listing: [String: Any] = ["files": [
            ["source_type": "documents", "file_id": "d0123456789abcdef", "format": "pdf", "reason_code": "encrypted", "size_bytes": 10, "modified": NSNull()],
            ["source_type": "documents", "file_id": "d0123456789abcdee", "format": "docx", "reason_code": "corrupt", "size_bytes": 10, "modified": NSNull()],
            ["source_type": "documents", "file_id": "d0123456789abcded", "format": "other", "reason_code": "unsupported_format", "size_bytes": 10, "modified": NSNull()],
            ["source_type": "documents", "file_id": "d0123456789abcdec", "format": "pdf", "reason_code": "too_large", "size_bytes": 10, "modified": NSNull()],
        ], "truncated": true]
        let lines = UnreadableFiles.lines(listing)
        XCTAssertEqual(lines.count, 5)
        XCTAssertTrue(lines[0].hasPrefix("A PDF is password-protected"))
        XCTAssertTrue(lines[1].hasPrefix("A Word document looks damaged"))
        XCTAssertTrue(lines[2].hasPrefix("A file is in a format Atlas cannot read yet"))
        XCTAssertTrue(lines[3].contains("too large"))
        XCTAssertEqual(lines[4], "More files could not be read than are shown here.")
        for code in ["encrypted", "corrupt", "unsupported_format", "too_large", "d0123456789", "docx"] {
            XCTAssertFalse(lines.joined(separator: " ").contains(code), code)
        }
    }

    func testPartiallyReadablePresentationExplainsTheMissingParts() throws {
        let row: [String: Any] = [
            "source_type": "documents", "file_id": "d" + String(repeating: "a", count: 24),
            "format": "pptx", "reason_code": "unread_document_parts"
        ]
        let listing = try XCTUnwrap(UnreadableFileList(["files": [row], "truncated": false]))
        XCTAssertFalse(listing.files[0].canPreviewPageImage)
        let words = UnreadableFiles.lines(["files": [row], "truncated": false]).joined()
        XCTAssertTrue(words.hasPrefix("A PowerPoint presentation"))
        XCTAssertTrue(words.contains("not notes, hidden slides, charts or embedded content"))
    }

    func testOnlyScannedPDFRowsOfferTemporaryImagePreview() throws {
        let cases = [("pdf", "ocr_required"), ("pdf", "encrypted"), ("docx", "ocr_required")]
        let rows: [[String: Any]] = cases.enumerated().map { index, pair in
            ["source_type": "documents", "file_id": "d" + String(repeating: String(index), count: 24),
             "format": pair.0, "reason_code": pair.1]
        }
        let listing = try XCTUnwrap(UnreadableFileList(["files": rows, "truncated": false]))
        XCTAssertEqual(listing.files.map(\.canPreviewPageImage), [true, false, false])
        XCTAssertTrue(listing.files.allSatisfy { !$0.retryable })
    }

    func testOnlyValidOrderedScannedPDFPagesAreOffered() throws {
        let template: [String: Any] = [
            "source_type": "documents", "file_id": "d" + String(repeating: "a", count: 24),
            "format": "pdf", "reason_code": "ocr_required", "review_page_count": 3,
        ]
        for (input, expected) in [([2, 5], [2, 5]), ([5, 2], []), ([2, 2], []), ([0, 2], []), ([2, 2001], [])] {
            let row = template.merging(["pages_needing_review": input]) { _, new in new }
            let list = try XCTUnwrap(UnreadableFileList(["files": [row], "truncated": false]))
            XCTAssertEqual(list.files.first?.reviewPages, expected)
        }
    }

    func testAnEmptyListAndAnUnknownCodeAreSaidPlainly() {
        XCTAssertEqual(UnreadableFiles.lines(["files": [], "truncated": false]), ["No unreadable files have been reported. Check indexing status for coverage."])
        XCTAssertEqual(UnreadableFiles.lines(["files": [["format": "new_kind", "reason_code": "new_reason"]], "truncated": false]), ["A file could not be read."])
    }

    func testWorkbookLimitationsMentionCellsRatherThanDocumentHeaders() {
        let text = UnreadableFiles.explanation(["format": "xlsx", "reason_code": "unread_document_parts"])
        XCTAssertTrue(text.hasPrefix("An Excel workbook was read only in part."))
        XCTAssertTrue(text.contains("supported cell values"))
        XCTAssertTrue(text.contains("not formulas"))
        XCTAssertFalse(text.contains("unread_document_parts"))
    }
}

extension UnreadableFilesTests {
    func testReasonsHaveStableFiltersAndOnlyTransientFailuresCanBeRetried() {
        XCTAssertEqual(UnreadableCategory.classify("unsupported_format"), .unsupported)
        XCTAssertEqual(UnreadableCategory.classify("ocr_required"), .scanned)
        XCTAssertEqual(UnreadableCategory.classify("timeout"), .retryable)
        XCTAssertEqual(UnreadableCategory.classify("encrypted"), .other)
    }
    func testFailedMailMessageDoesNotOfferFileIdentificationOrRetry() throws {
        let listing = try XCTUnwrap(UnreadableFileList(["files": [[
            "source_type": "mail", "file_id": "m" + String(repeating: "a", count: 24),
            "format": "message", "reason_code": "extraction_failed"
        ]], "truncated": false]))
        let row = try XCTUnwrap(listing.files.first)
        XCTAssertFalse(row.identifiable)
        XCTAssertFalse(row.retryable)
        XCTAssertFalse(row.canPreviewPageImage)
        XCTAssertTrue(row.explanation.contains("Attachments are not inspected."))
    }

}
