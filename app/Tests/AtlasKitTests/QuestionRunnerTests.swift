import CryptoKit
import Foundation
import XCTest
@testable import AtlasKit

/// UC-009 at the app-model level: the question flow the app model runs (QuestionRunner) against a scripted Core, for every Stop timing. Stop shows
/// Cancelled whether it is pressed before the task ID returns, while the task runs, or after it completed; Cancelled and Expired are never shown
/// as Failed, and a cancelled or expired task's answer is never fetched.
@MainActor
final class QuestionRunnerTests: XCTestCase {
    /// A scripted Core: `states` is what successive state polls return; once `cancel` is called every later poll returns "cancelled".
    final class ScriptedCore: QuestionClient {
        var states: [String]
        var cancelled: [String] = []
        var answers = 0
        var askCount = 0
        var unavailablePolls = 0
        var unavailableCancels = 0
        var cancelCalls = 0
        var onAsk: () -> Void = {}
        var onAnswer: () -> Void = {}
        var onState: (Int) -> Void = { _ in }
        private var polls = 0
        init(states: [String]) { self.states = states }

        func ask(question: String, scope: [String]) throws -> String { askCount += 1; onAsk(); return "task-1" }
        func state(_ taskID: String) throws -> String {
            polls += 1
            onState(polls)
            if unavailablePolls > 0 { unavailablePolls -= 1; throw AtlasError.local("Core restarting") }
            if !cancelled.isEmpty { return "cancelled" }
            return states.isEmpty ? "completed" : states.removeFirst()
        }
        func cancel(_ taskID: String) throws {
            cancelCalls += 1
            if unavailableCancels > 0 { unavailableCancels -= 1; throw AtlasError.local("Core restarting") }
            cancelled.append(taskID)
        }
        func answer(_ taskID: String) throws -> [String: Any] { onAnswer(); answers += 1; return ["text": "done", "citations": []] }
    }

    private func phase(_ outcome: QuestionOutcome) -> TaskPhase {
        switch outcome {
        case .answered(let phase, _): return phase
        case .ended(let phase): return phase
        }
    }

    func testStopPressedBeforeTheTaskIDReturnsCancelsThatTaskAndShowsCancelled() async throws {
        let core = ScriptedCore(states: ["queued", "running", "running"])
        let stop = StopSignal()
        core.onAsk = { XCTAssertNil(stop.request()) }  // the owner presses Stop while the Core has not answered with an ID yet
        let outcome = try await QuestionRunner.run(client: core, question: "q", scope: ["documents"], stop: stop, pollNanoseconds: 1_000)
        XCTAssertEqual(core.cancelled, ["task-1"])
        XCTAssertEqual(phase(outcome), .cancelled)
        XCTAssertEqual(core.answers, 0)  // never fetched, so never turned into Failed
    }

    func testStopPressedWhileTheTaskRunsShowsCancelledNotFailed() async throws {
        let core = ScriptedCore(states: ["queued"] + Array(repeating: "running", count: 400))  // still running whenever the Stop lands
        let stop = StopSignal()
        core.onState = { poll in
            if poll == 2 { Task { @MainActor in _ = try? await QuestionRunner.stop(client: core, signal: stop) } }
        }
        let outcome = try await QuestionRunner.run(client: core, question: "q", scope: ["documents"], stop: stop, pollNanoseconds: 2_000_000)
        XCTAssertFalse(core.cancelled.isEmpty)
        XCTAssertEqual(phase(outcome), .cancelled)
        XCTAssertNotEqual(phase(outcome), .failed)
        XCTAssertEqual(core.answers, 0)
    }

    func testStopDuringRestartIsRetriedForTheSameTaskWithoutFetchingAnAnswer() async throws {
        let core = ScriptedCore(states: ["running"])
        let stop = StopSignal()
        core.unavailableCancels = 1
        core.unavailablePolls = 2
        core.onAsk = { XCTAssertNil(stop.request()) }
        var pendingMessages = 0
        let result = try await QuestionRunner.run(
            client: core, question: "q", scope: ["documents"], stop: stop,
            pollNanoseconds: 0, reconnectPolls: 3, onStopFailed: { pendingMessages += 1 }
        )
        XCTAssertEqual(phase(result), .cancelled)
        XCTAssertEqual(pendingMessages, 1)
        XCTAssertEqual(core.cancelCalls, 2)
        XCTAssertEqual(core.cancelled, ["task-1"])
        XCTAssertEqual(core.askCount, 1)
        XCTAssertEqual(core.answers, 0)
    }

    func testStopPressedAfterTheTaskCompletedChangesNothing() async throws {
        let core = ScriptedCore(states: ["running", "completed"])
        let stop = StopSignal()
        let outcome = try await QuestionRunner.run(client: core, question: "q", scope: ["documents"], stop: stop, pollNanoseconds: 1_000)
        let sent = try await QuestionRunner.stop(client: core, signal: stop)
        XCTAssertFalse(sent)
        XCTAssertTrue(core.cancelled.isEmpty)
        XCTAssertEqual(phase(outcome), .completed)
        XCTAssertEqual(core.answers, 1)
    }

    /// Review 6097009203: a Stop that arrives after the Core committed completion, while the answer is still being fetched, keeps the result:
    /// no cancel is sent, no "could not stop" error is raised, and the outcome is Completed with its answer.
    func testStopPressedWhileTheCompletedAnswerIsBeingFetchedKeepsTheResultWithoutAnError() async throws {
        let core = ScriptedCore(states: ["running", "completed"])
        let stop = StopSignal()
        final class Box { var sent: Bool?; var stopFailed = false }
        let box = Box()
        core.onAnswer = { box.sent = stop.request() != nil }  // the owner presses Stop during the answer request
        let outcome = try await QuestionRunner.run(client: core, question: "q", scope: ["documents"], stop: stop, pollNanoseconds: 1_000, onStopFailed: { box.stopFailed = true })
        XCTAssertEqual(box.sent, false)
        XCTAssertFalse(box.stopFailed)
        XCTAssertTrue(core.cancelled.isEmpty)
        XCTAssertEqual(phase(outcome), .completed)
        XCTAssertEqual(core.answers, 1)
    }

    func testAnExpiredTaskShowsExpiredNeverFailedAndItsAnswerIsNotFetched() async throws {
        let core = ScriptedCore(states: ["running", "expired"])
        let outcome = try await QuestionRunner.run(client: core, question: "q", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000)
        XCTAssertEqual(phase(outcome), .expired)
        XCTAssertEqual(core.answers, 0)
    }

    func testANewQuestionNeverCarriesThePreviousStop() async throws {
        let stop = StopSignal()
        let first = ScriptedCore(states: ["completed"])
        _ = try await QuestionRunner.run(client: first, question: "q1", scope: ["documents"], stop: stop, pollNanoseconds: 1_000)
        XCTAssertNil(stop.request())  // a Stop after the first ended is not remembered for the next question
        let second = ScriptedCore(states: ["running", "completed"])
        let outcome = try await QuestionRunner.run(client: second, question: "q2", scope: ["documents"], stop: stop, pollNanoseconds: 1_000)
        XCTAssertTrue(second.cancelled.isEmpty)
        XCTAssertEqual(phase(outcome), .completed)
    }

    func testLateStopAcknowledgementDoesNotSuppressRetryEvenForTheSameDurableTask() throws {
        let signal = StopSignal()
        signal.begin()
        _ = signal.bind("task")
        XCTAssertEqual(signal.request(), "task")
        let original = try XCTUnwrap(signal.takeDelivery())
        signal.end()

        signal.begin()
        _ = signal.bind("task")
        XCTAssertEqual(signal.request(), "task")
        let current = try XCTUnwrap(signal.takeDelivery())
        XCTAssertFalse(signal.finishDelivery(original, accepted: true))
        XCTAssertTrue(signal.finishDelivery(current, accepted: false))
        XCTAssertTrue(signal.needsDelivery, "The reopened task may still need to deliver its own Stop.")
        let retry = try XCTUnwrap(signal.takeDelivery())
        XCTAssertTrue(signal.finishDelivery(retry, accepted: true))
        XCTAssertFalse(signal.needsDelivery)
    }

    func testAnOutstandingStopSuppressesDuplicatesButMayRetryAfterFailure() throws {
        let signal = StopSignal()
        signal.begin()
        _ = signal.bind("task")
        _ = signal.request()
        let original = try XCTUnwrap(signal.takeDelivery())
        _ = signal.request()
        XCTAssertNil(signal.takeDelivery(), "Repeated taps and polls must not send a concurrent Stop.")
        XCTAssertTrue(signal.finishDelivery(original, accepted: false))
        let retry = try XCTUnwrap(signal.takeDelivery())
        signal.markCompleted()
        XCTAssertFalse(signal.finishDelivery(retry, accepted: false))
        XCTAssertFalse(signal.needsDelivery)
    }

}

final class AskSubmissionTransportTests: XCTestCase {
    final class LostSubmissionReply: HTTPTransport {
        var requests: [(Data, String?)] = []
        var refuse = false
        func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
            XCTAssertEqual(method, "POST")
            XCTAssertEqual(target, "/v1/tasks")
            requests.append((body, headers["x-atlas-nonce"]))
            let version = ["x-atlas-api-version": "1.1"]
            if refuse { return .init(status: 403, headers: version, body: Data(#"{"code":"forbidden"}"#.utf8)) }
            if requests.count == 1 { throw AtlasError.local("Synthetic connection loss after saving the task") }
            return .init(status: 200, headers: version, body: Data(#"{"task_id":"task-original"}"#.utf8))
        }
    }

    func testLostReplyRetriesIdenticalIntentWithAFreshSignature() throws {
        let transport = LostSubmissionReply()
        let client = CoreClient(transport: transport, signer: .init(), clientID: "test-owner")
        XCTAssertEqual(try client.ask(question: "Synthetic question", scope: ["documents"]), "task-original")
        XCTAssertEqual(transport.requests.count, 2)
        XCTAssertEqual(transport.requests.first?.0, transport.requests.last?.0)
        XCTAssertNotNil(transport.requests.first?.1)
        XCTAssertNotEqual(transport.requests.first?.1, transport.requests.last?.1)
    }

    func testDefinitiveRefusalIsNotRetried() {
        let transport = LostSubmissionReply()
        transport.refuse = true
        let client = CoreClient(transport: transport, signer: .init(), clientID: "test-owner")
        XCTAssertThrowsError(try client.ask(question: "Synthetic question", scope: ["documents"]))
        XCTAssertEqual(transport.requests.count, 1)
    }
}
