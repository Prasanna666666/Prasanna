import Foundation

/// Exactly one Core task. An owner-created handoff is a read-only view of that
/// task; a device's own task is separately reachable through its normal Core
/// task route. No new task or approval is issued by refresh/resume.
public enum ContinuitySelection: Sendable {
    case owned(taskID: String, conversationID: String?)
    case readOnlyHandoff(taskID: String, expiresAt: String)

    public var taskID: String {
        switch self {
        case .owned(let id, _), .readOnlyHandoff(let id, _): return id
        }
    }
    public var canRequestStop: Bool {
        if case .owned = self { return true }
        return false
    }
}

public enum ContinuityFreshness: Sendable, Equatable {
    case notLoaded, reconnecting, current, offline, unavailable
}

/// Only a current verified Core observation may contain state or answer.
/// Offline/reconnecting/unavailable snapshots retain opaque identity only,
/// never a stale answer or a guessed terminal state.
public struct ContinuitySnapshot: Sendable {
    public let taskID: String
    public let conversationID: String?
    public let freshness: ContinuityFreshness
    public let phase: TaskPhase?
    public let answer: AnswerEnvelope?
    public let cancellationRequested: Bool?
    public let checkedAt: Date?
}

/// The native view controls when it refreshes. This actor does not run an
/// unbounded loop, create tasks, write files, or store personal content.
public actor ContinuitySession {
    private let core: NativeCoreClient
    private nonisolated let selection: ContinuitySelection
    private var knownConversationID: String?
    private var generation = 0
    private var visible: ContinuitySnapshot

    public init(core: NativeCoreClient, selection: ContinuitySelection) {
        self.core = core
        self.selection = selection
        let expected: String?
        if case .owned(_, let conversationID) = selection { expected = conversationID }
        else { expected = nil }
        knownConversationID = expected
        visible = ContinuitySnapshot(taskID: selection.taskID, conversationID: expected, freshness: .notLoaded,
                                     phase: nil, answer: nil, cancellationRequested: nil, checkedAt: nil)
    }

    public func snapshot() -> ContinuitySnapshot { visible }
    public nonisolated var canRequestStop: Bool { selection.canRequestStop }

    private func withoutData(_ freshness: ContinuityFreshness) -> ContinuitySnapshot {
        ContinuitySnapshot(taskID: selection.taskID, conversationID: knownConversationID, freshness: freshness,
                           phase: nil, answer: nil, cancellationRequested: nil, checkedAt: nil)
    }

    /// The host has lost its previously verified connection. Ignore any
    /// outstanding refresh result which returns after this observation.
    public func markOffline() {
        generation += 1
        visible = withoutData(.offline)
    }

    /// Reopen the same task through its permitted route. The owner-created
    /// share never escalates to normal task access, cancel or a follow-up.
    @discardableResult
    public func resume(now: Date = Date()) async -> ContinuitySnapshot {
        generation += 1
        let attempt = generation
        visible = withoutData(.reconnecting)
        do {
            switch selection {
            case .owned(let id, _):
                let task = try await core.task(id)
                guard attempt == generation else { return visible }
                if let known = knownConversationID, let actual = task.conversationId, known != actual {
                    throw NativeCoreError.invalidResponse
                }
                let answer: AnswerEnvelope?
                if task.state.hasAnswer {
                    do { answer = try await core.answer(id) }
                    catch NativeCoreError.permission { answer = nil }
                    catch NativeCoreError.changed { answer = nil }
                } else { answer = nil }
                guard attempt == generation else { return visible }
                knownConversationID = task.conversationId ?? knownConversationID
                visible = ContinuitySnapshot(taskID: id, conversationID: knownConversationID, freshness: .current,
                                             phase: task.state, answer: answer, cancellationRequested: task.cancelRequested, checkedAt: now)
            case .readOnlyHandoff(let id, let expires):
                guard let deadline = timestamp(expires), now < deadline else { throw NativeCoreError.changed }
                let shared = try await core.readHandoff(id)
                guard attempt == generation else { return visible }
                // API 1.1 does not reveal a conversation ID for a handoff.
                // Keep the original task ID, never fabricate a relationship.
                visible = ContinuitySnapshot(taskID: id, conversationID: nil, freshness: .current,
                                             phase: shared.state, answer: shared.answer, cancellationRequested: nil, checkedAt: now)
            }
        } catch {
            if attempt == generation {
                visible = withoutData((error as? NativeCoreError) == .unavailable ? .offline : .unavailable)
            }
        }
        return visible
    }

    /// Stop is explicit and available only for tasks reachable by the normal
    /// task route; the Core owns its final cancellation status. The next
    /// resume reads the same task, not a resubmitted question.
    @discardableResult
    public func requestStop(now: Date = Date()) async throws -> ContinuitySnapshot {
        guard selection.canRequestStop else { throw NativeCoreError.permission }
        generation += 1
        let attempt = generation
        visible = withoutData(.reconnecting)
        do {
            let task = try await core.cancel(selection.taskID)
            guard attempt == generation else { return visible }
            if let known = knownConversationID, let actual = task.conversationId, known != actual {
                throw NativeCoreError.invalidResponse
            }
            knownConversationID = task.conversationId ?? knownConversationID
            visible = ContinuitySnapshot(taskID: selection.taskID, conversationID: knownConversationID, freshness: .current,
                                         phase: task.state, answer: nil, cancellationRequested: task.cancelRequested, checkedAt: now)
            return visible
        } catch {
            if attempt == generation {
                visible = withoutData((error as? NativeCoreError) == .unavailable ? .offline : .unavailable)
            }
            throw error
        }
    }
}
