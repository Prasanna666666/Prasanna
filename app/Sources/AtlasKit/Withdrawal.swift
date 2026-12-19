import Foundation

/// What the screen does when the owner withdraws access to a source (MAC-20): every result shown from that source is taken off, every answer
/// that cites it is replaced by a plain notice, and a search or answer that comes back after the change is discarded instead of shown.
public enum Withdrawal {
    public static let removedNotice = "Removed: you turned off a source this answer used."
    /// Shown instead of a result (or an error) that comes back after the owner changed access while it ran.
    public static let staleNotice = "Your sources changed while this ran. Ask again to get an answer from what is allowed now."

    /// Permission is tied to a grant ID, not just a source name. Reconnecting Mail creates new access, not permission to show old results.
    public static func withdrawnSources(before: [[String: Any]], after: [[String: Any]]) -> Set<String> {
        let remainingIDs = Set(after.compactMap { $0["grant_id"] as? String })
        return Set(before.compactMap { grant in
            if let id = grant["grant_id"] as? String, remainingIDs.contains(id) { return nil }
            return grant["source_type"] as? String
        })
    }

    /// The Library after `withdrawn` source types lost access: their results are gone; a page left with nothing says so.
    public static func library(_ state: LoadState<LibraryPage>, withdrawn: Set<String>) -> LoadState<LibraryPage> {
        guard !withdrawn.isEmpty else { return state }
        let page: LibraryPage
        switch state {
        case .loaded(let shown), .partial(let shown, _): page = shown
        case .empty:
            return .partial(.init(results: [], coverageLine: nil), note: libraryAccessChanged)
        default: return state
        }
        let kept = LibraryPage(results: page.results.filter { !withdrawn.contains($0.sourceType) }, coverageLine: nil)
        return .partial(kept, note: libraryAccessChanged)
    }

    private static let libraryAccessChanged = "Source access changed. Search again to check what Atlas can read now."

    /// A citation list may be incomplete. Use the original search scope to protect uncited results; older history without
    /// that scope must be reopened through the Core after a withdrawal before it can be displayed again.
    public static func hidesScreenResult(requested: Set<String>?, withdrawn: Set<String>) -> Bool {
        guard !withdrawn.isEmpty else { return false }
        guard let requested else { return true }
        return !requested.isDisjoint(with: withdrawn)
    }

    /// Whether an answer must be taken off the screen because it cites a source that is no longer allowed.
    public static func hides(_ answer: AnswerView, withdrawn: Set<String>) -> Bool { !answer.sourceTypes.isDisjoint(with: withdrawn) }

    /// A fallback search can contain the same source excerpts as an answer.
    public static func hides(_ found: SearchOnlyView, withdrawn: Set<String>) -> Bool {
        found.passages.contains { withdrawn.contains($0.sourceType) }
    }
}

/// Stale continuations: work started before access changed is not shown when it comes back. Take a token before the request; after it, show the
/// result only if the token is still current. A withdrawal advances the generation.
public final class ResultGeneration {
    private var value = 0
    public init() {}
    public func token() -> Int { value }
    public func advance() { value += 1 }
    public func isCurrent(_ token: Int) -> Bool { token == value }
}

/// One request whose result must not outlive an access change (MAC-20, review 6098896232). The token is taken BEFORE the work starts; when the work
/// returns, its result or its error is delivered only if no withdrawal happened in between. Otherwise `stale` runs and neither is shown. A
/// withdrawal followed by re-enabling the same source still counts as a change: the generation only moves forward, so an older answer cannot
/// slip through. A retry after the change takes a new token and is delivered normally.
@MainActor
public enum Guarded {
    public static func run<T>(
        _ generation: ResultGeneration, work: () async throws -> T, deliver: (T) -> Void, failed: (Error) -> Void, stale: () -> Void
    ) async {
        let token = generation.token()
        do {
            let value = try await work()
            if generation.isCurrent(token) { deliver(value) } else { stale() }
        } catch {
            if generation.isCurrent(token) { failed(error) } else { stale() }
        }
    }
}
