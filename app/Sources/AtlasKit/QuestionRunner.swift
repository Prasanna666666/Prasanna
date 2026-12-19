import Foundation

/// The Core calls one asked question needs. `CoreClient` is the real one; the tests use a scripted one.
public protocol QuestionClient: AnyObject {
    func ask(question: String, scope: [String]) throws -> String
    func askSpecialists(question: String, scope: [String]) throws -> String
    func state(_ taskID: String) throws -> String
    func cancel(_ taskID: String) throws
    func answer(_ taskID: String) throws -> [String: Any]
}

extension QuestionClient {
    public func askSpecialists(question: String, scope: [String]) throws -> String {
        throw AtlasError.core(code: "not_found")  // never turn an unsupported mode into a direct submission
    }
}

extension CoreClient: QuestionClient {}

/// The owner's Stop for the question that is running. It may be pressed before the Core has returned the task ID (it is then applied to that task
/// as soon as the ID arrives), while the task runs, or after it ended (then it does nothing). A new question clears it, so a Stop can never cancel an
/// earlier turn. Used from the main actor only (the app model and `QuestionRunner`).
public final class StopSignal {
    struct Delivery: Equatable {
        let taskID: String
        fileprivate let attempt: UUID
    }

    private var cancellation = SubmissionCancellation()
    private var committed = false
    private var delivered = false
    private var inFlight: Delivery?
    public init() {}

    /// Only one Stop may be sent at once. Bind the acknowledgement to this exact attempt,
    /// even if the owner later reopens the same durable task ID.
    func takeDelivery() -> Delivery? {
        guard needsDelivery, let id = taskID else { return nil }
        let delivery = Delivery(taskID: id, attempt: UUID())
        inFlight = delivery
        return delivery
    }

    @discardableResult
    func finishDelivery(_ delivery: Delivery, accepted: Bool) -> Bool {
        guard !committed, delivery == inFlight else { return false }
        inFlight = nil
        delivered = accepted
        return true
    }

    public var needsDelivery: Bool { cancellation.requested && !delivered && !committed && inFlight == nil && cancellation.taskID != nil }

    /// After any terminal state, an outstanding Stop response cannot change what the app shows.
    public func markCompleted() { committed = true; inFlight = nil }

    public var taskID: String? { cancellation.taskID }
    public func begin() { cancellation.begin(); resetDelivery() }
    public func end() { cancellation.end(); resetDelivery() }

    private func resetDelivery() { committed = false; delivered = false; inFlight = nil }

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
        reconnectPolls: Int = defaultReconnectPolls, useSpecialists: Bool = false,
        onID: (String) -> Void = { _ in }, onState: (String) -> Void = { _ in }, onStopFailed: () -> Void = {}
    ) async throws -> QuestionOutcome {
        stop.begin()
        defer { stop.end() }
        let id = try await Task.detached {
            if useSpecialists { return try client.askSpecialists(question: question, scope: scope) }
            return try client.ask(question: question, scope: scope)
        }.value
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
            do { _ = try await deliverStop(client: client, signal: stop) } catch { onStopFailed() }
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
            phase = TaskPhase.from(coreState: state)
            if phase.isTerminal { stop.markCompleted() }
            onState(state)
            if phase.isTerminal || phase == .unknown { break }
            if stop.needsDelivery {  // a Stop the Core did not get (it was down): send it again now that it answers
                _ = try? await deliverStop(client: client, signal: stop)
            }
            try await Task.sleep(nanoseconds: pollNanoseconds)
        }
        guard phase == .completed || phase == .completedWithLimitations else { return .ended(phase) }
        let raw = try await readCompletedAnswer(client: client, id: id, delay: pollNanoseconds, retries: reconnectPolls)
        return .answered(phase, raw)
    }

    /// Core can also restart after reporting completion but before the answer is read.
    /// Retry this read only; never resubmit a question or retry a refusal from Core.
    private static func readCompletedAnswer(client: QuestionClient, id: String, delay: UInt64, retries: Int) async throws -> [String: Any] {
        var remaining = retries
        while true {
            try Task.checkCancellation()
            do {
                return try await Task.detached { try client.answer(id) }.value
            } catch AtlasError.local(let text) {
                guard remaining > 0 else { throw AtlasError.local(text) }
                remaining -= 1
                try await Task.sleep(nanoseconds: delay)
            }
        }
    }

    /// The owner pressed Stop: cancel the running task now if its ID is known, or have `run` cancel it the moment the ID arrives. Returns whether a
    /// cancel request was sent now; throws if it could not be delivered.
    @discardableResult
    public static func stop(client: QuestionClient, signal: StopSignal) async throws -> Bool {
        _ = signal.request()
        return try await deliverStop(client: client, signal: signal)
    }

    private static func deliverStop(client: QuestionClient, signal: StopSignal) async throws -> Bool {
        guard let delivery = signal.takeDelivery() else { return false }
        do {
            try await Task.detached { try client.cancel(delivery.taskID) }.value
            return signal.finishDelivery(delivery, accepted: true)
        } catch {
            guard signal.finishDelivery(delivery, accepted: false) else { return false }
            throw error
        }
    }
}
