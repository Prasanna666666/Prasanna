import Foundation

/// UC-L08 Model unavailable: there is no cloud fallback. When a question fails because the local model is not available, the app asks the Core what
/// Atlas found for it instead (API 1.1 `GET /v1/tasks/{id}/found`) and shows those passages, clearly labelled as found, not written: no answer was written.
public protocol SearchOnlyClient: AnyObject {
    /// Why a finished task ended (the task record's `terminal_reason`), or nil if the Core did not say.
    func failureReason(_ taskID: String) throws -> String?
    func searchOnly(_ taskID: String) throws -> [String: Any]
}

extension CoreClient: SearchOnlyClient {}

/// One passage Atlas found, in plain words: where it is, never a code.
public struct FoundPassage: Equatable {
    public let sourceID: String
    public let sourceType: String
    public let source: String
    public let title: String
    public let excerpt: String
    public let place: String
}

public struct SearchOnlyView: Equatable {
    public static let heading = "No answer was written. Here is what Atlas found."
    public static let explanation = "The model on this Mac is not available right now, so Atlas did not write an answer. These are the passages it found for your question in the sources you chose. Nothing was sent anywhere."

    public let passages: [FoundPassage]
    /// Set when there is nothing to show or the search did not cover everything.
    public let notice: String?

    /// Where in the source a passage is, from its locator (page, block, message part, header, attachment, sheet cell).
    static func place(_ locator: [String: Any]?) -> String {
        guard let locator, let kind = locator["kind"] as? String else { return "In the source" }
        switch kind {
        case "page":
            guard let page = locator["page"] as? Int, page > 0 else { return "In the source" }
            return "Page \(page)"
        case "block":
            guard let block = locator["block"] as? Int, (0..<Int.max).contains(block) else { return "In the source" }
            return "Section \(block + 1)"
        case "message_part":
            switch locator["message_part"] as? String {
            case "headers": return "Message details"
            case "thread": return "Earlier in the conversation"
            default: return "Message text"
            }
        case "header_field": return "Message details"
        case "attachment_part": return (locator["page"] as? Int).map { "Attachment, page \($0)" } ?? "Attachment"
        case "sheet_cell": return (locator["cell"] as? String).map { "Sheet \(((locator["sheet"] as? Int) ?? 0) + 1), cell \($0)" } ?? "Spreadsheet"
        default: return "In the source"
        }
    }

    /// Nil unless the Core says plainly that no answer was written because the model was not available: anything else is never shown as a fallback.
    public static func from(_ raw: [String: Any]) -> SearchOnlyView? {
        guard (raw["answer_written"] as? Bool) == false, (raw["reason"] as? String) == "model_unavailable", let state = raw["state"] as? String else { return nil }
        let rows = raw["results"] as? [[String: Any]] ?? []
        let passages = rows.compactMap { row -> FoundPassage? in
            guard let id = row["source_id"] as? String, let type = row["source_type"] as? String, let excerpt = row["excerpt"] as? String else { return nil }
            let title = (row["title"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "Untitled"
            return FoundPassage(sourceID: id, sourceType: type, source: SourceNames.title(type), title: title, excerpt: excerpt, place: place(row["locator"] as? [String: Any]))
        }
        let notice: String?
        switch state {
        case "results": notice = nil
        case "no_results": notice = "Atlas found nothing for this question in the sources you chose."
        case "partial": notice = "Atlas could not search everything in scope, so these results may be incomplete."
        case "partial_no_results": notice = "No matches in what Atlas could search. The search was incomplete."
        case "denied": notice = "Atlas is not allowed to search these sources any more, so nothing is shown."
        default: return nil
        }
        let coverage = raw["coverage"] as? [[String: Any]] ?? []
        let limited = coverage.filter { $0["coverage_limited"] as? Bool == true }
        let limitLine = state == "denied" || limited.isEmpty ? nil : LibraryOutcome.coverageLine(limited, .shared)
        let shortlist = state != "denied" && raw["ranked_shortlist"] as? Bool == true
            ? "Showing the best matches, not every match." : nil
        let text = [notice, limitLine, shortlist].compactMap { $0 }.joined(separator: " ")
        return SearchOnlyView(passages: state == "denied" ? [] : passages, notice: text.isEmpty ? nil : text)
    }
}

/// A question's outcome, plus what Atlas found when the answer could not be written because the model was not available.
public struct QuestionResult {
    public let outcome: QuestionOutcome
    public let found: SearchOnlyView?
    /// How it ended, in plain words with the next step (UC-016): from the outcome and, for a failed task, the Core's reason.
    public let ending: TaskEnding?

    public init(outcome: QuestionOutcome, found: SearchOnlyView?, ending: TaskEnding? = nil) {
        self.outcome = outcome; self.found = found; self.ending = ending ?? TaskEnding.of(outcome, reason: nil)
    }
}

extension QuestionRunner {
    /// `run`, then, only for a task that FAILED and whose Core reason is `model_unavailable`, the search-only alternative. A cancelled or expired
    /// task (Stop, time running out) never fetches it, and a fallback that cannot be fetched leaves the plain failure as it was.
    public static func runWithFallback(
        client: any QuestionClient & SearchOnlyClient, question: String, scope: [String], stop: StopSignal, pollNanoseconds: UInt64 = 300_000_000,
        reconnectPolls: Int = defaultReconnectPolls, useSpecialists: Bool = false,
        onID: (String) -> Void = { _ in }, onState: (String) -> Void = { _ in }, onStopFailed: () -> Void = {}
    ) async throws -> QuestionResult {
        var taskID: String?
        let outcome = try await run(
            client: client, question: question, scope: scope, stop: stop, pollNanoseconds: pollNanoseconds, reconnectPolls: reconnectPolls,
            useSpecialists: useSpecialists, onID: { id in taskID = id; onID(id) }, onState: onState, onStopFailed: onStopFailed
        )
        guard let id = taskID else { return QuestionResult(outcome: outcome, found: nil) }
        return await resultWithFallback(client: client, outcome: outcome, id: id)
    }

    /// Reopen a known failed task without submitting it again or trying its answer endpoint.
    public static func reopenFailure(client: any SearchOnlyClient, id: String) async -> QuestionResult {
        await resultWithFallback(client: client, outcome: .ended(.failed), id: id)
    }

    /// Keep the same plain local fallback when a question was reopened while Core was recovering it.
    public static func resumeWithFallback(
        client: any QuestionClient & SearchOnlyClient, id: String, stop: StopSignal,
        pollNanoseconds: UInt64 = 300_000_000, onState: (String) -> Void = { _ in }
    ) async throws -> QuestionResult {
        let outcome = try await resume(client: client, id: id, stop: stop, pollNanoseconds: pollNanoseconds, onState: onState)
        return await resultWithFallback(client: client, outcome: outcome, id: id)
    }

    private static func resultWithFallback(client: any SearchOnlyClient, outcome: QuestionOutcome, id: String) async -> QuestionResult {
        guard case .ended(.failed) = outcome else { return QuestionResult(outcome: outcome, found: nil) }
        // Why it failed, so the owner is told the real reason and the next step; a reason that cannot be read gives the generic failure wording.
        let reason = try? await Task.detached(operation: { try client.failureReason(id) }).value
        let found = reason == "model_unavailable" ? await searchOnlyFound(client: client, taskID: id) : nil
        return QuestionResult(outcome: outcome, found: found, ending: TaskEnding.ended(.failed, reason: reason))
    }

    /// What Atlas found for a failed task, or nil when the failure was not the model being unavailable (or the Core could not say).
    public static func fallback(client: any SearchOnlyClient, taskID: String) async -> SearchOnlyView? {
        guard let reason = try? await Task.detached(operation: { try client.failureReason(taskID) }).value, reason == "model_unavailable" else { return nil }
        return await searchOnlyFound(client: client, taskID: taskID)
    }

    /// The search-only results for a task already known to have failed because the model was not available.
    static func searchOnlyFound(client: any SearchOnlyClient, taskID: String) async -> SearchOnlyView? {
        guard let raw = try? await Task.detached(operation: { try client.searchOnly(taskID) }).value else { return nil }
        return SearchOnlyView.from(raw)
    }
}
