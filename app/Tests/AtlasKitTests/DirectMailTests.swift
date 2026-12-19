import AtlasKit
import XCTest

final class DirectMailTests: XCTestCase {
    private let google = "https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=http%3A%2F%2F127.0.0.1%3A9313%2Fatlas%2Fmail%2Fcallback"

    func testOnlyNamedProviderAndExactLocalReturnCanOpen() {
        XCTAssertNotNil(DirectMailProvider.gmail.authorizationURL(google))
        XCTAssertNil(DirectMailProvider.outlook.authorizationURL(google))
        XCTAssertNil(DirectMailProvider.gmail.authorizationURL(google.replacingOccurrences(of: "accounts.google.com", with: "accounts.google.com.example.invalid")))
        XCTAssertNil(DirectMailProvider.gmail.authorizationURL(google.replacingOccurrences(of: "127.0.0.1", with: "192.168.0.5")))
        XCTAssertNil(DirectMailProvider.gmail.authorizationURL(google.replacingOccurrences(of: "9313", with: "9")))
        XCTAssertNil(DirectMailProvider.gmail.authorizationURL(google + "&redirect_uri=duplicate"))
        XCTAssertNil(DirectMailProvider.gmail.authorizationURL(google + "#ignored"))
    }
}

extension DirectMailTests {
    func testOnlyExplicitConnectedMailIntentPrefillsThePrivateDraft() {
        XCTAssertEqual(DirectMailIntent.phrase(from: "Search my connected mail for Rail tickets"), "Rail tickets")
        XCTAssertEqual(DirectMailIntent.phrase(from: "Find in connected mail: flight"), "flight")
        XCTAssertNil(DirectMailIntent.phrase(from: "Do I have any Rail tickets?"))
        XCTAssertNil(DirectMailIntent.phrase(from: "Search connected mail for a\nb"))
        XCTAssertNil(DirectMailIntent.phrase(from: "Search connected mail for " + String(repeating: "a", count: 161)))
    }
}
