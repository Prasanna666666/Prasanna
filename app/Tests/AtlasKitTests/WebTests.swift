import XCTest
@testable import AtlasKit

final class WebTests: XCTestCase {
    func testAPageIsShownWithItsSourceAndAnUntrustedWarningAndInstructionLikeTextIsFlagged() {
        let response: [String: Any] = ["url": "https://hours.example.org/opening", "domain": "hours.example.org", "retrieved_at": "2026-11-23T09:00:00Z", "text": "Open Monday to Friday.", "truncated": false, "injection_flags": ["instruction_like_text"], "trust": "untrusted", "authority": "none"]
        let page = WebOutcome.page(response)
        XCTAssertEqual(page?.domain, "hours.example.org")
        XCTAssertTrue(page?.note.contains("never acts on what a page says") == true)
        XCTAssertEqual(page?.warnings, ["This page contains text that looks like instructions. Atlas does not follow it."])
        XCTAssertNil(WebOutcome.page([:]))
    }

    func testPublicPageMustStayUntrustedAndMatchTheExplicitlyRequestedHost() {
        let source = "https://hours.example.org/schedule"
        var response: [String: Any] = ["url": source, "domain": "hours.example.org", "text": "Fixture text",
                                       "trust": "untrusted", "authority": "none"]
        XCTAssertNotNil(WebOutcome.page(response, expectedHost: "hours.example.org"))
        XCTAssertNil(WebOutcome.page(response, expectedHost: "another.example.org"))
        response["authority"] = "owner"
        XCTAssertNil(WebOutcome.page(response))
        response["authority"] = "none"
        response["url"] = "https://hours.example.org:9443/schedule"
        XCTAssertNil(WebOutcome.page(response))
    }

    func testHostsAndAddressesAreCheckedInPlainWordsBeforeAnythingIsSent() {
        XCTAssertNotNil(WebOutcome.hosts(["hosts": []]).notice)
        guard case .loaded(let hosts) = WebOutcome.hosts(["hosts": ["a.example.org"]]) else { return XCTFail() }
        XCTAssertEqual(hosts, ["a.example.org"])
        XCTAssertNil(WebOutcome.hostProblem("Example.org "))
        XCTAssertNotNil(WebOutcome.hostProblem("https://example.org"))
        XCTAssertNotNil(WebOutcome.hostProblem("localhost"))
        XCTAssertEqual(WebOutcome.problem(address: "http://a.example.org/x", hosts: ["a.example.org"]), "Enter a public HTTPS address without sign-in details or a custom port.")
        XCTAssertTrue(WebOutcome.problem(address: "https://b.example.org/x", hosts: ["a.example.org"])?.contains("Add b.example.org") == true)
        XCTAssertNil(WebOutcome.problem(address: "https://a.example.org/x", hosts: ["a.example.org"]))
        XCTAssertNotNil(WebOutcome.problem(address: "https://a.example.org:9443/x", hosts: ["a.example.org"]))
        XCTAssertNotNil(WebOutcome.problem(address: "https://name:a@a.example.org/x", hosts: ["a.example.org"]))

        XCTAssertTrue(WebOutcome.message(forCoreCode: "timeout").contains("did not answer in time"))
        XCTAssertTrue(WebOutcome.message(forCoreCode: "network_unavailable").contains("Local features are still available"))
    }
}

extension WebTests {
    func testComparisonNormalizesSameSiteAddressWithoutAllowingCredentialsOrUnknownHosts() {
        let hosts = ["example.org"]
        XCTAssertEqual(WebOutcome.comparisonAddress("https://EXAMPLE.org:443/#intro", hosts: hosts),
                       WebOutcome.comparisonAddress("https://example.org/", hosts: hosts))
        XCTAssertEqual(WebOutcome.comparisonAddress("https://example.org/x?a=1#heading", hosts: hosts), "https://example.org/x?a=1")
        XCTAssertNil(WebOutcome.comparisonAddress("https://user:secret@example.org/", hosts: hosts))
        XCTAssertNil(WebOutcome.comparisonAddress("https://outside.example.org/", hosts: hosts))
    }
}

extension WebTests {
    func testPublicFormOutlineIsOptionalAndUsesOnlyClosedFieldKinds() {
        let response: [String: Any] = [
            "url": "https://example.com/",
            "domain": "example.com",
            "trust": "untrusted",
            "authority": "none",
            "text": "Public text"
        ]
        XCTAssertNil(WebOutcome.page(response)?.formOutline)
        var withForms = response
        let control: [String: Any] = ["kind": "email", "required": true]
        withForms["form_outline"] = ["forms": [["fields": [control], "partial": false]], "partial": false]
        XCTAssertEqual(WebOutcome.page(withForms)?.formOutline?.forms.first?.fields.first?.display, "Email (required)")
        withForms["form_outline"] = ["forms": [["fields": [["kind": "run", "required": true]], "partial": false]], "partial": false]
        XCTAssertNil(WebOutcome.page(withForms)?.formOutline)
        withForms["authority"] = "page"
        XCTAssertNil(WebOutcome.page(withForms))
    }
}

extension WebTests {
    func testBrowserHandoffUsesOnlyTheOwnerAddressAfterTheSameSiteWasRead() {
        let response: [String: Any] = [
            "url": "https://example.com/redirect-result", "domain": "example.com",
            "trust": "untrusted", "authority": "none", "text": "Public page"
        ]
        guard let page = WebOutcome.page(response) else { return XCTFail("valid fixture") }
        XCTAssertEqual(WebOutcome.manualBrowserAddress("https://example.com/original#section", hosts: ["example.com"], verifiedPage: page)?.absoluteString,
                       "https://example.com/original")
        XCTAssertNil(WebOutcome.manualBrowserAddress("https://other.example.com/", hosts: ["example.com", "other.example.com"], verifiedPage: page))
        XCTAssertNil(WebOutcome.manualBrowserAddress("https://example.com/", hosts: [], verifiedPage: page))
        XCTAssertNil(WebOutcome.manualBrowserAddress("https://user:pass@example.com/", hosts: ["example.com"], verifiedPage: page))
    }
}

extension WebTests {
    func testWikipediaSearchStagesOnlyExactWordsForAnAllowedPublicSite() throws {
        let host = WikipediaSearchReview.host
        XCTAssertNil(WikipediaSearchReview("  ", hosts: [host]))
        XCTAssertNil(WikipediaSearchReview("test\nprivate", hosts: [host]))
        XCTAssertNil(WikipediaSearchReview("test", hosts: ["other.example"]))
        XCTAssertNil(WikipediaSearchReview(String(repeating: "¿", count: 121), hosts: [host]))
        let text = "C++ & ../x?search=other # テスト"
        let review = try XCTUnwrap(WikipediaSearchReview(" " + text + " ", hosts: [host]))
        XCTAssertEqual(review.query, text)
    }
}
