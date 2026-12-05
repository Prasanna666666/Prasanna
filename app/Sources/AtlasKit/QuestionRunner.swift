import Foundation

/// The Core calls one asked question needs. `CoreClient` is the real one; the tests use a scripted one.
public protocol QuestionClient: AnyObject {
    func ask(question: String, scope: [String]) throws -> String
    func state(_ taskID: String) throws -> String
    func cancel(_ taskID: String) throws
    func answer(_ taskID: String) throws -> [String: Any]
}

extension CoreClient: QuestionClient {}

/// The owner's Stop for the question that is running. It may be pressed before the Core has returned the task ID (it is then applied to that task
/// as soon as the ID arrives), while the task runs, or after it ended (then it does nothing). A new question clears it, so a Stop can never cancel an
/// earlier turn. Used from the main actor only (the app model and `QuestionRunner`).
public final class StopSignal {
    private var cancellation = SubmissionCancellation()
    private var committed = false
    private var delivered = false
    public init() {}

    /// The Core accepted the cancel for this task (it records it durably, so it survives a Core restart).
    public func markDelivered() { delivered = true }
    /// A Stop was pressed for the running task but the Core has not yet accepted it (for example the Core was restarting): `run` sends it again.
    public var needsDelivery: Bool { cancellation.requested && !delivered && !committed && cancellation.taskID != nil }

    /// The Core reported the task completed: from here a Stop has nothing to cancel, so it is a no-op (no cancel sent, no error shown) and the
    /// result is kept.
    public func markCompleted() { committed = true }

    public var taskID: String? { cancellation.taskID }
    public func begin() { cancellation.begin(); committed = false; delivered = false }
    public func end() { cancellation.end(); committed = false; delivered = false }
    /// True when Stop was pressed before the ID was known.
    public func bind(_ id: String) -> Bool { cancellation.bind(id) }
    /// Records the Stop and returns the task to cancel now, if its ID is known.
    public func request() -> String? { committed ? nil : cancellation.request() }
}

/// How a question ended, as the app shows it. `answered` only for a completed task (with or without limitations); a cancelled, expired or failed
/// task ends with its own phase and its answer is never fetched, so Stop shows Cancelled and running out of time shows Expired, never Failed.
public enum QuestionOutcome {
    case answered(TaskPhase, [String: Any])
    case ended(TaskPhase)
}

@MainActor
public enum QuestionRunner {
    /// How many consecutive polls may find the Core unreachable (it is restarting) before the question gives up with the plain "cannot be
    /// reached" error. The task itself is durable in the Core, so a restart is waited out, not reported as a failure.
    public static let defaultReconnectPolls = 100

    /// Ask one question and follow it to its end. `onID` is called once the Core has returned the task ID, `onState` with every Core state seen,
    /// `onStopFailed` if a Stop could not be delivered (it is sent again once the Core answers; if the task ends first it ends as the Core says).
    public static func run(
        client: QuestionClient, question: String, scope: [String], stop: StopSignal, pollNanoseconds: UInt64 = 300_000_000,
        reconnectPolls: Int = defaultReconnectPolls,
        onID: (String) -> Void = { _ in }, onState: (String) -> Void = { _ in }, onStopFailed: () -> Void = {}
    ) async throws -> QuestionOutcome {
        stop.begin()
        defer { stop.end() }
        let id = try await Task.detached { try client.ask(question: question, scope: scope) }.value
        return try await follow(client: client, id: id, stop: stop, pollNanoseconds: pollNanoseconds,
                                reconnectPolls: reconnectPolls, onID: onID, onState: onState, onStopFailed: onStopFailed)
    }

    /// Follow a durable task from history. Core recovery owns execution; opening the task sends no submission.
    public static func resume(
        client: QuestionClient, id: String, stop: StopSignal, pollNanoseconds: UInt64 = 300_000_000,
        reconnectPolls: Int = defaultReconnectPolls, onState: (String) -> Void = { _ in }
    ) async throws -> QuestionOutcome {
        stop.begin()
        defer { stop.end() }
        return try await follow(client: client, id: id, stop: stop, pollNanoseconds: pollNanoseconds,
                                reconnectPolls: reconnectPolls, onID: { _ in }, onState: onState, onStopFailed: {})
    }

    private static func follow(
        client: QuestionClient, id: String, stop: StopSignal, pollNanoseconds: UInt64,
        reconnectPolls: Int, onID: (String) -> Void, onState: (String) -> Void, onStopFailed: () -> Void
    ) async throws -> QuestionOutcome {
        let stopNow = stop.bind(id)
        onID(id)
        if stopNow {
            do { try await Task.detached { try client.cancel(id) }.value; stop.markDelivered() } catch { onStopFailed() }
        }
        var phase = TaskPhase.unknown
        var unreachable = 0
        while true {
            let state: String
            do {
                state = try await Task.detached { try client.state(id) }.value
                unreachable = 0
            } catch AtlasError.local(let text) {
                // The Core is not answering (restarting after a crash or an update). Its task and any Stop it accepted are durable, so wait
                // for it within a bound instead of showing a failure that did not happen.
                unreachable += 1
                if unreachable > reconnectPolls { throw AtlasError.local(text) }
                try await Task.sleep(nanoseconds: pollNanoseconds)
                continue
            }
            onState(state)
            phase = TaskPhase.from(coreState: state)
            if phase.isTerminal || phase == .unknown { break }
            if stop.needsDelivery {  // a Stop the Core did not get (it was down): send it again now that it answers
                let resent = try? await Task.detached(operation: { try client.cancel(id) }).value
                if resent != nil { stop.markDelivered() }
            }
            try await Task.sleep(nanoseconds: pollNanoseconds)
        }
        guard phase == .completed || phase == .completedWithLimitations else { return .ended(phase) }
        stop.markCompleted()  // a Stop pressed while the answer is fetched keeps the completed result and shows no error
        let raw = try await Task.detached { try client.answer(id) }.value
        return .answered(phase, raw)
    }

    /// The owner pressed Stop: cancel the running task now if its ID is known, or have `run` cancel it the moment the ID arrives. Returns whether a
    /// cancel request was sent now; throws if it could not be delivered.
    @discardableResult
    public static func stop(client: QuestionClient, signal: StopSignal) async throws -> Bool {
        guard let id = signal.request() else { return false }
        try await Task.detached { try client.cancel(id) }.value
        signal.markDelivered()
        return true
    }
}
