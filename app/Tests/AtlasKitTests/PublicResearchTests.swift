import Foundation
import XCTest
@testable import AtlasKit

final class PublicResearchTests: XCTestCase {
    private var response: [String: Any] {
        ["url": "https://example.test/record", "domain": "example.test", "authority": "none",
         "trust": "untrusted", "retrieved_at": "2026-12-15T10:30:00.123456+00:00",
         "text": "Public record", "truncated": false, "injection_flags": [String]()]
    }

    func testDatedResultRequiresMatchingHTTPSProvenanceAndNoAuthority() throws {
        let result = try XCTUnwrap(PublicResearch(response))
        XCTAssertEqual(result.domain, "example.test")
        XCTAssertEqual(result.text, "Public record")
        XCTAssertFalse(result.limited)
        for (key, value) in [("domain", "other.test"), ("retrieved_at", "today"), ("authority", "tool"),
                             ("url", "https://user:secret@example.test/record")] {
            var changed = response
            changed[key] = value
            XCTAssertNil(PublicResearch(changed), key)
        }
    }

    func testQueryMustBeNonemptyAndWithinWireLimits() {
        XCTAssertEqual(PublicResearch.query("  sky forecast  "), "sky forecast")
        XCTAssertNil(PublicResearch.query("   "))
        XCTAssertNil(PublicResearch.query("one\ntwo"))
        XCTAssertNil(PublicResearch.query(String(repeating: "a", count: 257)))
    }
}

extension PublicResearchTests {
    func testPinRecognizesTheSamePageWithAnotherFragment() throws {
        func source(_ address: String) throws -> PublicResearch {
            try XCTUnwrap(PublicResearch([
                "url": address, "domain": "example.org", "retrieved_at": "2026-12-01T10:00:00Z",
                "text": "Test page", "truncated": false, "injection_flags": [String](),
                "trust": "untrusted", "authority": "none"
            ]))
        }
        let first = try source("https://example.org:443/article#first")
        XCTAssertTrue(first.matchesPage(try source("https://EXAMPLE.org/article#second")))
        XCTAssertFalse(first.matchesPage(try source("https://example.org/other")))
    }
}

extension PublicResearchTests {
    func testStudyOutlineUsesAnExactBudgetAndRejectsMissingGoals() throws {
        for minutes in [15, 30, 60] {
            let plan = try XCTUnwrap(StudyOutline(goal: "  Understand electricity tariffs ", minutes: minutes))
            XCTAssertEqual(plan.goal, "Understand electricity tariffs")
            XCTAssertEqual(plan.frameMinutes + plan.readMinutes + plan.recallMinutes, minutes)
            XCTAssertGreaterThan(plan.readMinutes, plan.recallMinutes)
        }
        XCTAssertNil(StudyOutline(goal: " ", minutes: 15))
        XCTAssertNil(StudyOutline(goal: "one\ntwo", minutes: 30))
        XCTAssertNil(StudyOutline(goal: "Valid goal", minutes: 0))
    }
}

extension PublicResearchTests {
    func testStudyBriefKeepsExactWordsAndRefusesFlaggedAndDuplicateSources() throws {
        func page(_ address: String, _ text: String, flags: [String] = []) throws -> PublicResearch {
            var payload = response
            payload["url"] = address
            payload["text"] = text
            payload["injection_flags"] = flags
            return try XCTUnwrap(PublicResearch(payload))
        }
        let line = "Electricity tariffs vary by time and the network zone."
        let first = try page("https://example.test/one", "Unrelated opening statement. " + line)
        let repeated = try page("https://example.test/one#same", line)
        let flagged = try page("https://example.test/flagged", line, flags: ["instruction"])
        let second = try page("https://example.test/two", line)
        let brief = StudyBrief(goal: "Compare electricity tariffs", pages: [first, repeated, flagged, second])
        XCTAssertEqual(brief.evidence.map(\.excerpt), [line, line])
        XCTAssertEqual(brief.evidence.map(\.url), [first.url, second.url])
        XCTAssertEqual(brief.excludedCount, 2)
        XCTAssertTrue(brief.sameSite)
        XCTAssertTrue(brief.sameWording)
        XCTAssertTrue(StudyBrief(goal: "What about trees", pages: [first]).evidence.isEmpty)
    }
}
