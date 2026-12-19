import XCTest
@testable import AtlasKit

final class XLiveReadTests: XCTestCase {
    let account = "123456789012345"

    func testMeteredPreviewIsBoundToOneAccountAndExactProviderCap() throws {
        var wire: [String: Any] = ["account": account, "limit": 5, "ticket": String(repeating: "a", count: 48),
                                   "expires_in": 120, "may_use_credits": true]
        XCTAssertNotNil(XLivePreview.parse(wire, account: account))
        XCTAssertNil(XLivePreview.parse(wire, account: "42"))
        wire["limit"] = 6
        XCTAssertNil(XLivePreview.parse(wire, account: account))
        XCTAssertFalse(XLivePreview.acceptsBearer("example-token\nUnexpected: injected"))
    }

    func testMeteredResultsNeverGrantAuthorityAndAreBoundToPreview() throws {
        let wire: [String: Any] = ["account": account, "limit": 5, "ticket": String(repeating: "a", count: 48),
                                   "expires_in": 120, "may_use_credits": true]
        let preview = try XCTUnwrap(XLivePreview.parse(wire, account: account))
        var result: [String: Any] = ["account": account, "limit": 5, "trust": "untrusted", "authority": "none", "more": true,
                                      "posts": [["id": "25", "published": "2026-12-18T18:35:00Z", "text": "Inert post", "shortened": false]]]
        XCTAssertEqual(XLiveResult.parse(result, preview: preview)?.posts.first?.text, "Inert post")
        result["authority"] = "send"
        XCTAssertNil(XLiveResult.parse(result, preview: preview))
    }
}
