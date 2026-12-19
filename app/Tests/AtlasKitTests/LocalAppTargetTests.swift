import Foundation
import XCTest
@testable import AtlasKit

final class LocalAppTargetTests: XCTestCase {
    func testOnlyExactSystemPathAndIdentityMatch() {
        for target in LocalAppTarget.allCases {
            let exact = URL(fileURLWithPath: target.expectedPath, isDirectory: true)
            XCTAssertTrue(target.matchesSystemApp(location: exact, identifier: target.bundleIdentifier))
            XCTAssertFalse(target.matchesSystemApp(location: exact, identifier: nil))
            XCTAssertFalse(target.matchesSystemApp(location: exact, identifier: "local.lookalike"))
            let lookalike = URL(fileURLWithPath: "/Applications/" + exact.lastPathComponent, isDirectory: true)
            XCTAssertFalse(target.matchesSystemApp(location: lookalike, identifier: target.bundleIdentifier))
            let external = URL(string: "https://example.invalid" + target.expectedPath)!
            XCTAssertFalse(target.matchesSystemApp(location: external, identifier: target.bundleIdentifier))
        }
    }
}
