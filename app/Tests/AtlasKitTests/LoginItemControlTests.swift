import XCTest
@testable import AtlasKit

@MainActor
final class LoginItemControlTests: XCTestCase {
    final class Service: LoginItemService {
        enum Refusal: Error { case denied }
        var status: LoginItemStatus = .off
        var registration: LoginItemStatus = .enabled
        var refuse = false
        var calls: [String] = []

        func register() throws {
            calls.append("register")
            if refuse { throw Refusal.denied }
            status = registration
        }

        func unregister() throws {
            calls.append("unregister")
            if refuse { throw Refusal.denied }
            status = .off
        }
    }

    func testTurningOnAndOffUsesTheSystemStateAndIgnoresRepeatedRequests() {
        let service = Service()
        XCTAssertEqual(LoginItemResult.setEnabled(true, service: service).status, .enabled)
        XCTAssertEqual(LoginItemResult.setEnabled(true, service: service).status, .enabled)
        XCTAssertEqual(LoginItemResult.setEnabled(false, service: service).status, .off)
        XCTAssertEqual(LoginItemResult.setEnabled(false, service: service).status, .off)
        XCTAssertEqual(service.calls, ["register", "unregister"])
    }

    func testAnApprovalRequestRemainsPendingAndCanBeWithdrawn() {
        let service = Service()
        service.registration = .needsApproval
        let result = LoginItemResult.setEnabled(true, service: service)
        XCTAssertEqual(result.status, .needsApproval)
        XCTAssertNil(result.failure)
        XCTAssertEqual(LoginItemResult.setEnabled(false, service: service).status, .off)
        XCTAssertEqual(service.calls, ["register", "unregister"])
    }

    func testARefusalOrUnconfirmedChangeDoesNotClaimAtlasWillOpen() {
        let service = Service()
        service.refuse = true
        let refused = LoginItemResult.setEnabled(true, service: service)
        XCTAssertEqual(refused.status, .off)
        XCTAssertNotNil(refused.failure)
        service.refuse = false
        service.registration = .off
        let unchanged = LoginItemResult.setEnabled(true, service: service)
        XCTAssertEqual(unchanged.status, .off)
        XCTAssertNotNil(unchanged.failure)
        service.status = .unavailable
        XCTAssertEqual(LoginItemResult.setEnabled(true, service: service).status, .unavailable)
        XCTAssertEqual(service.calls, ["register", "register"])
    }
}

extension LoginItemControlTests {
    func testOwnerInteractionRequiredGetsSignInLaunchState() {
        let result: (identity: Int?, state: LaunchState?) = LaunchState.resolveIdentity {
            throw AtlasError.local("keychain_interaction_required")
        }
        XCTAssertNil(result.identity)
        XCTAssertEqual(result.state, .needsOwnerSignIn)
    }
}

extension LoginItemControlTests {
    func testClosingALastWindowKeepsTheCoreOnlyWhenTheOwnerOptsIn() {
        XCTAssertTrue(BackgroundHostPolicy.shouldQuitAfterClosingLastWindow(keepHosting: false))
        XCTAssertFalse(BackgroundHostPolicy.shouldQuitAfterClosingLastWindow(keepHosting: true))
    }
}
