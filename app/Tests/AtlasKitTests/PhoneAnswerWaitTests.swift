import XCTest
@testable import AtlasKit

final class PhoneAnswerWaitTests: XCTestCase {
    func testWaitingStopsAtTheFirstTerminalState() async throws {
        var states = ["running", "completed"]
        try await PhoneAnswerWait.untilTerminal(interval: .zero) {
            XCTAssertFalse(states.isEmpty)
            return states.isEmpty ? "failed" : states.removeFirst()
        }
        XCTAssertTrue(states.isEmpty)
    }

    func testWaitingNeverStartsAnotherPollAfterTheDeadline() async {
        do {
            try await PhoneAnswerWait.untilTerminal(timeout: .zero) {
                XCTFail("the deadline has passed")
                return "running"
            }
            XCTFail("a deadline must surface as a timeout")
        } catch PhoneAnswerWait.Failure.timedOut {
        } catch {
            XCTFail("Unexpected error: \(error)")
        }
    }

    func testCancellationStopsPollingBeforeTheNextRequest() async {
        let started = expectation(description: "first poll")
        let wait = Task {
            var requests = 0
            try await PhoneAnswerWait.untilTerminal(interval: .seconds(30)) {
                requests += 1
                XCTAssertEqual(requests, 1)
                started.fulfill()
                return "running"
            }
        }
        await fulfillment(of: [started], timeout: 5)
        wait.cancel()
        do {
            try await wait.value
            XCTFail("waiting should have been cancelled")
        } catch is CancellationError {
        } catch {
            XCTFail("Unexpected error: \(error)")
        }
    }
}
