import Foundation

/// UC-016 and UC-002: how a question ended, in plain words, with the next concrete step. Every terminal Core state has its own wording, and a
/// failure says why (from the task record's closed `terminal_reason` vocabulary), so a cancelled or expired task is never described as failed,
/// a partial answer is never described as complete, and an answer with no evidence never reads as an answer from sources. No raw code, path or
/// Core text is ever shown: an unknown reason gets the generic failure wording.
public struct TaskEnding: Equatable {
    public enum Kind: Equatable {
        case completed, completedWithLimitations, insufficientEvidence, failed(Failure), cancelled, expired
    }

    /// Why a task failed, from the Core's `terminal_reason`.
    public enum Failure: Equatable {
        case interrupted, notCheckable, modelUnavailable, notAllowed, unknown

        public static func from(reason: String?) -> Failure {
            switch reason {
            case "needs_attention": return .interrupted
            case "citation_failed": return .notCheckable
            case "model_unavailable": return .modelUnavailable
            case "denied": return .notAllowed
            default: return .unknown
            }
        }
    }

    public let kind: Kind
    public let headline: String
    public let detail: String?
    /// What the owner can do next; nil only when nothing is needed.
    public let nextStep: String?
    public let evidenceNotes: [String]

    public init(kind: Kind, evidenceNotes: [String] = []) {
        self.kind = kind
        self.evidenceNotes = evidenceNotes
        switch kind {
        case .completed:
            headline = "Completed"; detail = nil; nextStep = nil
        case .completedWithLimitations:
            headline = "Completed, with limitations"
            detail = "Part of this answer could not be fully checked or some sources were not searched."
            nextStep = "Read the notes under the answer before you rely on it."
        case .insufficientEvidence:
            headline = "No answer: not enough evidence"
            detail = "Atlas didn’t find enough usable evidence, so it didn’t write an answer."
            nextStep = "Add or turn on the source that holds this information, or ask the question in other words."
        case .cancelled:
            headline = "Cancelled"
            detail = "You stopped this before it finished. No answer was given."
            nextStep = "Ask again whenever you want."
        case .expired:
            headline = "This ran out of time"
            detail = "Atlas stopped because this took longer than the time allowed. It did not finish, and no answer was given."
            nextStep = "Ask again, or ask about fewer sources at once."
        case .failed(let failure):
            headline = "This could not be finished"
            switch failure {
            case .interrupted:
                detail = "The work was interrupted and could not be resumed safely. No answer was given."
                nextStep = "Ask the question again."
            case .notCheckable:
                detail = "The answer could not be checked against your sources, so Atlas is not showing it."
                nextStep = "Ask again, or ask a narrower question."
            case .modelUnavailable:
                detail = "The local model on this Mac is not available right now. Atlas never sends your questions elsewhere."
                nextStep = "Check that the model drive is connected, then ask again."
            case .notAllowed:
                detail = "Atlas is not allowed to search the sources this question needed. Nothing was searched."
                nextStep = "Turn on access to those sources in Settings, then ask again."
            case .unknown:
                detail = "Something went wrong inside Atlas. Nothing was sent anywhere."
                nextStep = "Ask again. If it keeps happening, restart Atlas."
            }
        }
    }

    /// The ending of a task that ended without an answer (Core state plus its `terminal_reason`). Nil for a phase that is not an end.
    public static func ended(_ phase: TaskPhase, reason: String?) -> TaskEnding? {
        switch phase {
        case .cancelled: return TaskEnding(kind: .cancelled)
        case .expired: return TaskEnding(kind: .expired)
        case .failed: return TaskEnding(kind: .failed(Failure.from(reason: reason)))
        case .completed, .completedWithLimitations: return TaskEnding(kind: phase == .completed ? .completed : .completedWithLimitations)
        default: return nil
        }
    }

    /// The ending of a task that completed with an answer. A partial answer with no citation whose limits say not everything could be done is
    /// the Core's no-evidence answer: it is shown as insufficient evidence, never as an answer.
    public static func answered(_ phase: TaskPhase, answer: [String: Any]) -> TaskEnding {
        let citations = answer["citations"] as? [Any] ?? []
        let limits = answer["limitations"] as? [String] ?? []
        if phase == .completedWithLimitations, citations.isEmpty, limits.contains("partial_work") {
            let view = AnswerView(answer)
            return TaskEnding(kind: .insufficientEvidence, evidenceNotes: view.sourceCoverageLines + view.notSearched)
        }
        return TaskEnding(kind: phase == .completed ? .completed : .completedWithLimitations)
    }

    /// The ending of an outcome, given the task's `terminal_reason` when it ended without an answer.
    public static func of(_ outcome: QuestionOutcome, reason: String?) -> TaskEnding? {
        switch outcome {
        case .answered(let phase, let raw): return answered(phase, answer: raw)
        case .ended(let phase): return ended(phase, reason: reason)
        }
    }
}
