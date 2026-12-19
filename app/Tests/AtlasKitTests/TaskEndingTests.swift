import XCTest
@testable import AtlasKit

/// UC-016 / UC-002 / UC-009: every way a question ends has its own plain words and next step, and the question flow keeps a Stop and the task's
/// real ending across a Core restart.
final class TaskEndingTests: XCTestCase {
    private func noCodes(_ ending: TaskEnding, file: StaticString = #filePath, line: UInt = #line) {
        for text in [ending.headline, ending.detail ?? "", ending.nextStep ?? ""] {
            XCTAssertNil(text.range(of: "[a-z]+_[a-z]+", options: .regularExpression), "raw code in: \(text)", file: file, line: line)
        }
    }

    func testCompletedSaysCompletedAndNeedsNoStep() {
        let ending = TaskEnding.answered(.completed, answer: ["answer": "x", "citations": [["quote": "q"]], "limitations": []])
        XCTAssertEqual(ending.kind, .completed)
        XCTAssertEqual(ending.headline, "Completed")
        XCTAssertNil(ending.nextStep)
    }

    func testPartialSaysWithLimitationsAndTellsTheOwnerToReadTheNotes() {
        let ending = TaskEnding.answered(.completedWithLimitations, answer: ["answer": "x", "citations": [["quote": "q"]], "limitations": ["figures_unproven"]])
        XCTAssertEqual(ending.kind, .completedWithLimitations)
        XCTAssertEqual(ending.headline, "Completed, with limitations")
        XCTAssertEqual(ending.nextStep, "Read the notes under the answer before you rely on it.")
        noCodes(ending)
    }

    func testTheNoEvidenceAnswerIsInsufficientEvidenceNeverAnAnswer() {
        let raw: [String: Any] = ["answer": "No usable source was found for this question, so no answer was produced.", "citations": [], "limitations": ["partial_work"]]
        let ending = TaskEnding.answered(.completedWithLimitations, answer: raw)
        XCTAssertEqual(ending.kind, .insufficientEvidence)
        XCTAssertEqual(ending.headline, "No answer: not enough evidence")
        XCTAssertTrue(ending.detail?.contains("didn’t find enough usable evidence") ?? false)
        XCTAssertNotNil(ending.nextStep)
        noCodes(ending)
        // a cited partial answer with the same limit is still an answer with limitations, and an uncited completed one is completed
        XCTAssertEqual(TaskEnding.answered(.completedWithLimitations, answer: ["citations": [["quote": "q"]], "limitations": ["partial_work"]]).kind, .completedWithLimitations)
        XCTAssertEqual(TaskEnding.answered(.completed, answer: ["citations": [], "limitations": ["partial_work"]]).kind, .completed)
    }

    func testNoEvidenceKeepsIndexLimitButNeverIncludesAnswerText() {
        let raw: [String: Any] = [
            "answer": "not for display", "citations": [], "limitations": ["partial_work"],
            "coverage": ["sources": [["source_type": "documents", "state": "indexing", "searched": 1, "total": 2]]],
        ]
        let ending = TaskEnding.answered(.completedWithLimitations, answer: raw)
        XCTAssertEqual(ending.kind, .insufficientEvidence)
        XCTAssertEqual(ending.evidenceNotes.count, 1)
        XCTAssertTrue(ending.evidenceNotes[0].contains("1 of 2 indexed"))
        XCTAssertFalse(ending.evidenceNotes.joined().contains("not for display"))
    }

    func testEveryFailureReasonHasItsOwnWordsAndNextStep() throws {
        let cases: [(String?, TaskEnding.Failure, String)] = [
            ("needs_attention", .interrupted, "Ask the question again."),
            ("citation_failed", .notCheckable, "Ask again, or ask a narrower question."),
            ("model_unavailable", .modelUnavailable, "Check that the model drive is connected, then ask again."),
            ("denied", .notAllowed, "Turn on access to those sources in Settings, then ask again."),
            ("something_new", .unknown, "Ask again. If it keeps happening, restart Atlas."),
            (nil, .unknown, "Ask again. If it keeps happening, restart Atlas."),
        ]
        var details = Set<String>()
        for (reason, failure, step) in cases {
            let ending = try XCTUnwrap(TaskEnding.ended(.failed, reason: reason))
            XCTAssertEqual(ending.kind, .failed(failure), "\(String(describing: reason))")
            XCTAssertEqual(ending.headline, "This could not be finished")
            XCTAssertEqual(ending.nextStep, step)
            noCodes(ending)
            details.insert(ending.detail ?? "")
        }
        XCTAssertEqual(details.count, 5)  // five distinct explanations (the unknown reason and no reason share the generic one)
    }

    func testCancelledAndExpiredHaveTheirOwnWordsAndAreNeverFailed() throws {
        for reason in [nil, "cancelled", "expired", "needs_attention"] {
            let cancelled = try XCTUnwrap(TaskEnding.ended(.cancelled, reason: reason))
            XCTAssertEqual(cancelled.kind, .cancelled)
            XCTAssertEqual(cancelled.headline, "Cancelled")
            let expired = try XCTUnwrap(TaskEnding.ended(.expired, reason: reason))
            XCTAssertEqual(expired.kind, .expired)
            XCTAssertEqual(expired.headline, "This ran out of time")
            for ending in [cancelled, expired] {
                XCTAssertNotEqual(ending.headline, "This could not be finished")
                XCTAssertNotNil(ending.nextStep)
                noCodes(ending)
            }
        }
        XCTAssertNil(TaskEnding.ended(.working, reason: nil))
    }
}

/// A Core that goes away (restarting) for a number of polls and then answers again, as after a crash or an update.
final class RestartingCore: QuestionClient, SearchOnlyClient {
    var downForPolls: Int
    var downForCancels: Int
    var states: [String]
    var reason: String?
    var cancelled: [String] = []
    var cancelAttempts = 0
    var answers = 0
    var downForAnswers = 0
    var answerRefused = false
    var polledTaskIDs: [String] = []
    var answeredTaskIDs: [String] = []
    var onAsk: () -> Void = {}
    init(downForPolls: Int, downForCancels: Int = 0, states: [String], reason: String? = nil) {
        self.downForPolls = downForPolls; self.downForCancels = downForCancels; self.states = states; self.reason = reason
    }

    func ask(question: String, scope: [String]) throws -> String { onAsk(); return "task-1" }
    func state(_ taskID: String) throws -> String {
        polledTaskIDs.append(taskID)
        if downForPolls > 0 { downForPolls -= 1; throw AtlasError.local("unreachable") }
        if !cancelled.isEmpty { return "cancelled" }  // the Core recorded the Stop durably
        return states.isEmpty ? "completed" : states.removeFirst()
    }
    func cancel(_ taskID: String) throws {
        cancelAttempts += 1
        if downForCancels > 0 { downForCancels -= 1; throw AtlasError.local("unreachable") }
        cancelled.append(taskID)
    }
    func answer(_ taskID: String) throws -> [String: Any] {
        answers += 1
        answeredTaskIDs.append(taskID)
        if downForAnswers > 0 { downForAnswers -= 1; throw AtlasError.local("unreachable") }
        if answerRefused { throw AtlasError.core(code: "source_denied") }
        return ["answer": "done", "citations": [["quote": "q"]], "limitations": []]
    }
    func failureReason(_ taskID: String) throws -> String? { reason }
    func searchOnly(_ taskID: String) throws -> [String: Any] { [:] }
}

@MainActor
final class QuestionRestartTests: XCTestCase {
    func testReopeningHistoryFollowsTheSameDurableTaskAcrossARestartWithoutSubmitting() async throws {
        let core = RestartingCore(downForPolls: 2, states: ["queued", "running", "completed"])
        core.onAsk = { XCTFail("Reopening history must not submit another question") }
        let stop = StopSignal()
        var states: [String] = []
        let result = try await QuestionRunner.resume(client: core, id: "saved-task", stop: stop, pollNanoseconds: 1_000) { state in
            XCTAssertEqual(stop.taskID, "saved-task")
            states.append(state)
        }
        guard case .answered(.completed, _) = result else { return XCTFail("Expected the saved task's answer") }
        XCTAssertEqual(states, ["queued", "running", "completed"])
        XCTAssertEqual(core.polledTaskIDs, Array(repeating: "saved-task", count: 5))
        XCTAssertEqual(core.answeredTaskIDs, ["saved-task"])
        XCTAssertTrue(core.cancelled.isEmpty)
        XCTAssertNil(stop.taskID)
    }

    func testReopeningHistoryRetriesTheSameAnswerIfCoreRestartsAfterCompletion() async throws {
        let core = RestartingCore(downForPolls: 0, states: ["completed"])
        core.downForAnswers = 2
        core.onAsk = { XCTFail("Reading the saved answer must never submit a new question") }
        let result = try await QuestionRunner.resume(
            client: core, id: "saved-task", stop: StopSignal(), pollNanoseconds: 1_000, reconnectPolls: 2
        )
        guard case .answered(.completed, let raw) = result else { return XCTFail("Expected the saved answer") }
        XCTAssertEqual(raw["answer"] as? String, "done")
        XCTAssertEqual(core.polledTaskIDs, ["saved-task"])
        XCTAssertEqual(core.answeredTaskIDs, ["saved-task", "saved-task", "saved-task"])
    }

    func testReadingTheCompletedAnswerHasABoundedRetryAndNeverRetriesARefusal() async throws {
        let core = RestartingCore(downForPolls: 0, states: ["completed", "completed"])
        core.downForAnswers = 10
        do {
            _ = try await QuestionRunner.resume(client: core, id: "saved-task", stop: StopSignal(), pollNanoseconds: 1_000, reconnectPolls: 1)
            XCTFail("The reconnect budget should be exhausted")
        } catch AtlasError.local(_) {}
        XCTAssertEqual(core.answers, 2)
        core.downForAnswers = 0
        core.answerRefused = true
        do {
            _ = try await QuestionRunner.resume(client: core, id: "saved-task", stop: StopSignal(), pollNanoseconds: 1_000, reconnectPolls: 3)
            XCTFail("The Core refused the answer")
        } catch AtlasError.core(let code) {
            XCTAssertEqual(code, "source_denied")
        }
        XCTAssertEqual(core.answers, 3)
    }

    func testACoreRestartWhileTheTaskRunsIsWaitedOutAndTheTaskEndsAsTheCoreSays() async throws {
        let core = RestartingCore(downForPolls: 5, states: ["running", "completed"])
        let result = try await QuestionRunner.runWithFallback(client: core, question: "q", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000, reconnectPolls: 10)
        guard case .answered(.completed, _) = result.outcome else { return XCTFail("a restart is not a failure") }
        XCTAssertEqual(result.ending?.kind, .completed)
    }

    func testAStopTheCoreCouldNotReceiveWhileRestartingIsSentAgainAndShowsCancelled() async throws {
        let core = RestartingCore(downForPolls: 3, downForCancels: 1, states: Array(repeating: "running", count: 50))
        let stop = StopSignal()
        final class Box { var stopFailed = false }
        let box = Box()
        core.onAsk = { XCTAssertNil(stop.request()) }  // Stop before the ID returned; the first cancel finds the Core down
        let result = try await QuestionRunner.runWithFallback(
            client: core, question: "q", scope: ["documents"], stop: stop, pollNanoseconds: 1_000, reconnectPolls: 10, onStopFailed: { box.stopFailed = true }
        )
        XCTAssertTrue(box.stopFailed)
        XCTAssertEqual(core.cancelAttempts, 2)  // delivered on the second try, once the Core answered again
        XCTAssertEqual(core.cancelled, ["task-1"])
        guard case .ended(.cancelled) = result.outcome else { return XCTFail("Stop shows Cancelled, never Failed") }
        XCTAssertEqual(result.ending?.kind, .cancelled)
        XCTAssertEqual(core.answers, 0)
    }

    func testAStopAlreadyDeliveredIsNotSentAgainAfterARestart() async throws {
        let core = RestartingCore(downForPolls: 0, states: ["running"] + Array(repeating: "running", count: 5))
        let stop = StopSignal()
        core.onAsk = { XCTAssertNil(stop.request()) }
        let result = try await QuestionRunner.run(client: core, question: "q", scope: ["documents"], stop: stop, pollNanoseconds: 1_000, reconnectPolls: 10)
        XCTAssertEqual(core.cancelAttempts, 1)
        guard case .ended(.cancelled) = result else { return XCTFail("cancelled") }
    }

    func testACoreThatNeverComesBackEndsWithTheUnreachableMessageNotATaskFailure() async throws {
        let core = RestartingCore(downForPolls: 1_000, states: [])
        do {
            _ = try await QuestionRunner.run(client: core, question: "q", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000, reconnectPolls: 3)
            XCTFail("a Core that never answers is reported")
        } catch let error as AtlasError {
            XCTAssertEqual(error.message, "Atlas is not running or cannot be reached. Open Atlas and try again.")
        }
        XCTAssertEqual(core.downForPolls, 1_000 - 4)  // bounded: the first poll and exactly three retries
    }

    func testAFailedTaskCarriesItsReasonAndNextStepAndAnExpiredOneIsNeverFailed() async throws {
        let failed = RestartingCore(downForPolls: 0, states: ["running", "failed"], reason: "needs_attention")
        let result = try await QuestionRunner.runWithFallback(client: failed, question: "q", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000)
        XCTAssertEqual(result.ending?.kind, .failed(.interrupted))
        XCTAssertEqual(result.ending?.nextStep, "Ask the question again.")
        let expired = RestartingCore(downForPolls: 0, states: ["running", "expired"], reason: "expired")
        let late = try await QuestionRunner.runWithFallback(client: expired, question: "q", scope: ["documents"], stop: StopSignal(), pollNanoseconds: 1_000)
        XCTAssertEqual(late.ending?.kind, .expired)
    }
}
