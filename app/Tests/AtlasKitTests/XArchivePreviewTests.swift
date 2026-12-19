import Foundation
import XCTest
@testable import AtlasKit

final class XArchivePreviewTests: XCTestCase {
    let exported = """
    window.YTD.tweets.part0 = [
      {"tweet":{"id_str":"15","created_at":"Wed Oct 10 20:19:24 +0000 2018","full_text":"Café local example","private":"not displayed"}},
      {"tweet":{"id_str":"22","created_at":"Thu Oct 11 20:19:24 +0000 2018","full_text":"Second example"}},
      {"directMessage":{"text":"Private message not a post"}}
    ];
    """

    func testReadsOnlyPostsRanksByPublishedDateAndFiltersLocally() throws {
        let preview = try XArchivePreview.parse(Data(exported.utf8))
        XCTAssertEqual(preview.posts.map(\.id), ["22", "15"])
        XCTAssertEqual(preview.posts.last?.text, "Café local example")
        XCTAssertEqual(preview.entries, 3)
        XCTAssertEqual(preview.omitted, 1)
        XCTAssertEqual(preview.matching("cafe", locale: Locale(identifier: "nl_NL")).map(\.id), ["15"])
    }

    func testRefusesTrailingCodeAndDoesNotInterpretAPostAsMarkupOrACommand() throws {
        XCTAssertThrowsError(try XArchivePreview.parse(Data((exported + "someCode()").utf8)))
        XCTAssertThrowsError(try XArchivePreview.parse(Data(exported.replacingOccurrences(of: "YTD.tweets.", with: "YTD.directMessages.").utf8)))
        let data = Data(#"[{"tweet":{"id_str":"4","created_at":"Wed Oct 10 20:19:24 +0000 2018","full_text":"<script>not executable</script>"}}]"#.utf8)
        XCTAssertEqual(try XArchivePreview.parse(data).posts.first?.text, "<script>not executable</script>")
    }

    func testAmbiguousDuplicateIdsAreWithheldAndTheByteCapIsExplicit() throws {
        let data = Data(#"[{"tweet":{"id_str":"4","created_at":"Wed Oct 10 20:19:24 +0000 2018","full_text":"one"}},{"tweet":{"id_str":"4","created_at":"Wed Oct 10 20:19:24 +0000 2018","full_text":"two"}}]"#.utf8)
        let preview = try XArchivePreview.parse(data)
        XCTAssertEqual(preview.posts, [])
        XCTAssertEqual(preview.omitted, 2)
        XCTAssertThrowsError(try XArchivePreview.parse(Data(repeating: 0x20, count: XArchivePreview.maxBytes + 1)))
    }

    func testSplitExportDeduplicatesAndNeverResurrectsConflictingPosts() throws {
        let first = Data(exported.utf8)
        let second = Data(exported
            .replacingOccurrences(of: "part0", with: "part1")
            .replacingOccurrences(of: "Café local example", with: "Conflicting original text").utf8)
        let third = Data(exported.replacingOccurrences(of: "part0", with: "part2").utf8)
        let result = try XArchivePreview.parseParts([first, second, third])
        XCTAssertEqual(result.posts.map(\.id), ["22"])
        XCTAssertEqual(result.entries, 9)
        XCTAssertEqual(result.omitted, 8)
        let justDuplicated = try XArchivePreview.parseParts([first, third])
        XCTAssertEqual(justDuplicated.posts.map(\.id), ["22", "15"])
        XCTAssertThrowsError(try XArchivePreview.parseParts([first, Data("not an archive".utf8)]))
        XCTAssertThrowsError(try XArchivePreview.parseParts(Array(repeating: first, count: XArchivePreview.maxParts + 1)))
    }

}
