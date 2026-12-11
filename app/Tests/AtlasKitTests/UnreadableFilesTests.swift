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

    func testAnEmptyListAndAnUnknownCodeAreSaidPlainly() {
        XCTAssertEqual(UnreadableFiles.lines(["files": [], "truncated": false]), ["No unreadable files have been reported. Check indexing status for coverage."])
        XCTAssertEqual(UnreadableFiles.lines(["files": [["format": "new_kind", "reason_code": "new_reason"]], "truncated": false]), ["A file could not be read."])
    }
}
