import Foundation

public struct SourceWatcher: Identifiable, Sendable {
    public enum State: String, Sendable {
        case active, paused, stopped
        case budgetReached = "budget_reached"

        public var label: String {
            switch self {
            case .active: return "Watching"
            case .paused: return "Paused"
            case .stopped: return "Stopped because source access is off"
            case .budgetReached: return "Daily check limit reached"
            }
        }
    }

    public let id: String
    public let state: State
    public let cadenceMinutes: Int
    public let dailyBudget: Int
    public let pollsToday: Int
    public let changesSeen: Int

    static func decodeList(_ response: [String: Any]) throws -> [SourceWatcher] {
        let invalid = AtlasError.core(code: "internal_error")
        guard let rows = response["watchers"] as? [[String: Any]] else { throw invalid }
        let watchers = try rows.map { row -> SourceWatcher in
            guard let id = row["watcher_id"] as? String, !id.isEmpty,
                  let rawState = row["state"] as? String, let state = State(rawValue: rawState),
                  let cadence = row["cadence_minutes"] as? Int, SourceWatcherChange.allowedRange.contains(cadence),
                  let budget = row["daily_budget"] as? Int, SourceWatcherChange.allowedRange.contains(budget),
                  let polls = row["polls_today"] as? Int, polls >= 0,
                  let changes = row["changes_seen"] as? Int, changes >= 0 else { throw invalid }
            return SourceWatcher(id: id, state: state, cadenceMinutes: cadence, dailyBudget: budget, pollsToday: polls, changesSeen: changes)
        }
        guard Set(watchers.map(\.id)).count == watchers.count else { throw invalid }
        return watchers
    }
}

public enum SourceWatcherChange: Sendable {
    case paused(Bool)
    case limits(cadenceMinutes: Int, dailyBudget: Int)

    public static let allowedRange = 1...1440

    var requestBody: [String: Any] {
        switch self {
        case .paused(let pause): return ["paused": pause]
        case .limits(let cadence, let budget): return ["cadence_minutes": cadence, "daily_budget": budget]
        }
    }

    func isConfirmed(by watcher: SourceWatcher) -> Bool {
        switch self {
        case .paused(true): return watcher.state == .paused
        case .paused(false): return watcher.state == .active || watcher.state == .budgetReached
        case .limits(let cadence, let budget): return watcher.cadenceMinutes == cadence && watcher.dailyBudget == budget
        }
    }
}
