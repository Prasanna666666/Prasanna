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

extension PhoneAnswerWaitTests {
    func testTerminalStatusPreservesCancellationAndTheCoreFailureReason() async throws {
        for (raw, reason, expected) in [("cancelled", "cancelled", TaskEnding.Kind.cancelled),
                                        ("expired", "expired", .expired),
                                        ("failed", "model_unavailable", .failed(.modelUnavailable))] {
            var states = [PhoneAnswerWait.Status(state: "running", reason: nil), .init(state: raw, reason: reason)]
            let end = try await PhoneAnswerWait.terminalStatus(interval: .zero) { states.removeFirst() }
            XCTAssertEqual(TaskEnding.ended(end.phase, reason: end.reason)?.kind, expected)
        }
    }

    func testAnUnknownStateIsNotTreatedAsACompletedAnswer() async throws {
        let end = try await PhoneAnswerWait.terminalStatus { .init(state: "unknown-fixture", reason: nil) }
        XCTAssertEqual(end.phase, .unknown)
        XCTAssertNil(TaskEnding.ended(end.phase, reason: end.reason))
    }
}

extension PhoneAnswerWaitTests {
    func testTransientDisconnectsResumePollingAndDoNotMaskCancelled() async throws {
        var calls = 0
        let result = try await PhoneAnswerWait.terminalStatus(interval: .zero, reconnectPolls: 1) {
            calls += 1
            if calls == 1 || calls == 3 { throw AtlasError.local("offline") }
            return .init(state: calls == 2 ? "running" : "cancelled", reason: calls == 2 ? nil : "cancelled")
        }
        XCTAssertEqual(calls, 4)
        XCTAssertEqual(result.phase, .cancelled)
    }

    func testTransportRetryBudgetAndSignedRefusalAreDifferent() async throws {
        var calls = 0
        do {
            _ = try await PhoneAnswerWait.terminalStatus(interval: .zero, reconnectPolls: 1) {
                calls += 1
                throw AtlasError.local("offline")
            }
            XCTFail("Disconnect cannot confirm a terminal state")
        } catch AtlasError.local {
            XCTAssertEqual(calls, 2)
        }
        calls = 0
        do {
            _ = try await PhoneAnswerWait.terminalStatus(interval: .zero, reconnectPolls: 1) {
                calls += 1
                throw AtlasError.core(code: "forbidden")
            }
            XCTFail("A signed refusal must stop polling")
        } catch AtlasError.core(let code) {
            XCTAssertEqual(code, "forbidden")
            XCTAssertEqual(calls, 1)
        }
    }
}
