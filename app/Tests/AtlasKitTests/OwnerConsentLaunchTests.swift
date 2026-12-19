import AtlasKit
import XCTest

@MainActor
final class OwnerConsentLaunchTests: XCTestCase {
    func testFreshOwnerIsEnrolledOnceBeforeConsentReturns() async throws {
        var reads = 0
        var enrolments = 0
        let result = try await LaunchState.readOwnerConsent(canEnrol: true, read: {
            reads += 1
            if reads == 1 { throw AtlasError.core(code: "unauthenticated") }
            return "owner consent"
        }, enrol: { enrolments += 1 })
        XCTAssertEqual(result, "owner consent")
        XCTAssertEqual(reads, 2)
        XCTAssertEqual(enrolments, 1)
    }

    func testFailedAuthenticationDoesNotLoopOrEnrolWithoutBootstrap() async throws {
        for canEnrol in [false, true] {
            var reads = 0
            var enrolments = 0
            do {
                let _: String = try await LaunchState.readOwnerConsent(canEnrol: canEnrol, read: {
                    reads += 1
                    throw AtlasError.core(code: "unauthenticated")
                }, enrol: { enrolments += 1 })
                XCTFail("Owner consent did not succeed")
            } catch AtlasError.core(let code) {
                XCTAssertEqual(code, "unauthenticated")
            }
            XCTAssertEqual(reads, canEnrol ? 2 : 1)
            XCTAssertEqual(enrolments, canEnrol ? 1 : 0)
        }
    }
}
