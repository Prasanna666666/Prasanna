import Foundation
import XCTest
@testable import AtlasKit

final class LocalHeadlineDeskTests: XCTestCase {
    private func preview(_ id: String, _ path: String, _ headline: String, _ day: String) throws -> NewsFilePreview {
        try NewsFilePreview.decode([
            "entry_count": 1, "accepted": 1,
            "headlines": [["id": id, "title": headline, "published": day + "T10:00:00Z",
                           "source_url": "https://example.invalid/" + path]],
        ])
    }

    func testDuplicatesIgnoreFragmentsButKeepArticleQueryIDs() throws {
        let first = try preview("a", "article?id=1#intro", "Old compiler article", "2026-12-11")
        let updated = try preview("b", "article?id=1#new", "New compiler article", "2026-12-12")
        let other = try preview("c", "article?id=2", "Model notes", "2026-12-13")
        XCTAssertEqual(LocalHeadlineDesk.headlines(from: [first, updated, other]).map(\.id), ["c", "b"])
        XCTAssertEqual(LocalHeadlineDesk.headlines(from: [first, updated, other], matching: "COMPILER").map(\.id), ["b"])
    }
}

extension LocalHeadlineDeskTests {
    func testPriorityUsesDistinctLiteralTopicsAndPreservesDateOrderForTies() throws {
        let recent = try preview("a", "article?id=1", "Model and runtime", "2026-12-13")
        let older = try preview("b", "article?id=2", "Model compiler", "2026-12-12")
        let oldest = try preview("c", "article?id=3", "Compiler", "2026-12-11")
        let result = LocalHeadlineDesk.prioritised(
            from: [oldest, older, recent], matching: "", topics: "compiler,COMPILER, model"
        )
        XCTAssertEqual(result.map(\.headline.id), ["b", "a", "c"])
        XCTAssertEqual(result.map(\.matchedTopics), [["compiler", "model"], ["model"], ["compiler"]])
    }
}

extension LocalHeadlineDeskTests {
    func testDuplicateLinkKeepsProvenanceAcrossFilesWithoutMergingQueryIDs() throws {
        let first = try preview("a", "article?id=1#old", "Compiler", "2026-12-11")
        let updated = try preview("b", "article?id=1#new", "New compiler", "2026-12-12")
        let other = try preview("c", "article?id=2", "Model", "2026-12-13")
        let rows = LocalHeadlineDesk.prioritised(from: [first, updated, other], matching: "", topics: "")
        XCTAssertEqual(rows.map(\.headline.id), ["c", "b"])
        XCTAssertEqual(rows.map(\.fileNumbers), [[3], [1, 2]])
        let remaining = LocalHeadlineDesk.prioritised(from: [first, other], matching: "", topics: "")
        XCTAssertEqual(remaining.map(\.headline.id), ["c", "a"])
        XCTAssertEqual(remaining.map(\.fileNumbers), [[2], [1]])
    }
}

extension LocalHeadlineDeskTests {
    func testSavedFeedDistinguishesAnUpdateFromThePublicationDate() throws {
        let file = try NewsFilePreview.decode([
            "entry_count": 1, "accepted": 1,
            "headlines": [["id": "a", "title": "Update only", "published": "2026-12-13T10:00:00Z",
                           "reported_date_kind": "updated", "source_url": "https://example.invalid/?p=31"]]
        ])
        XCTAssertEqual(file.headlines.first?.dateLabel, "Reported update: 2026-12-13 · publication date not supplied")
    }
}

extension LocalHeadlineDeskTests {
    func testDailyNewsPreservesPublisherUpdateAndGroupsMatchingWordingUnderFollowedTopic() throws {
        let first: [String: Any] = [
            "id": "aaaaaaaaaaaaaaaaaaaaaaaa", "title": "Physics report", "published": "2026-12-10T10:00:00Z",
            "reported_date_kind": "published", "reported_updated_at": "2026-12-17T14:00:00Z",
            "publisher_category": "analysis", "source_url": "https://one.example/news",
        ]
        var second = first
        second["id"] = "bbbbbbbbbbbbbbbbbbbbbbbb"
        second["source_url"] = "https://two.example/news"
        let feed = try NewsFilePreview.decode(["entry_count": 2, "accepted": 2, "headlines": [first, second]])
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-17T18:00:00Z"))
        let ranked = LocalHeadlineDesk.prioritised(from: [feed], matching: "", topics: "Physics")
        let groups = LocalHeadlineDesk.dailyGroups(ranked, muted: "", now: now)
        XCTAssertEqual(groups.count, 1)
        XCTAssertEqual(groups.first?.linked.count, 1)
        XCTAssertEqual(LocalHeadlineDesk.byTopic(groups).first?.id, "Physics")
        XCTAssertTrue(LocalHeadlineDesk.dailyGroups(ranked, muted: "Physics", now: now).isEmpty)
    }
}

extension LocalHeadlineDeskTests {
    func testInvalidFilterDraftIsNeverTruncatedToAUsablePrefix() {
        let overlong = String(repeating: "a", count: LocalHeadlineDesk.maxTopicLength + 1)
        XCTAssertNil(LocalHeadlineDesk.topicTerms("Climate, " + overlong))
        XCTAssertNil(LocalHeadlineDesk.topicTerms((1...9).map { "Topic \($0)" }.joined(separator: ", ")))
        XCTAssertNil(LocalHeadlineDesk.topicTerms("one\ntwo"))
        XCTAssertNil(LocalHeadlineDesk.topicTerms(String(repeating: "  ", count: 151)))
        XCTAssertEqual(LocalHeadlineDesk.topicTerms("Fiscal policy, fiscal policy, , Cricket"), ["Fiscal policy", "Cricket"])
        XCTAssertEqual(LocalHeadlineDesk.topicTerms(""), [])
    }
}
