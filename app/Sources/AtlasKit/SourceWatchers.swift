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

    public enum AlertMode: String, CaseIterable, Sendable {
        case anyChange = "any_change", newOnly = "new_only", editedOnly = "edited_only"

        public var label: String {
            switch self {
            case .anyChange: return "New, changed or removed"
            case .newOnly: return "New items only"
            case .editedOnly: return "Changes to existing items only"
            }
        }
    }

    public let id: String
    public let state: State
    public let cadenceMinutes: Int
    public let dailyBudget: Int
    public let pollsToday: Int
    public let changesSeen: Int
    public let lastPollUnavailable: Bool
    public let alertMode: AlertMode
    public let stopAfter: Date?
    public let scheduleFinished: Bool
    public var prepareReview: Bool? = nil
    public var notificationPending = false

    public var statusLabel: String { scheduleFinished ? "Stopped at the time you chose" : state.label }

    public var isConnector: Bool { id.hasPrefix("connector_") }

    public var title: String {
        guard isConnector else { return SourceNames.title(id) }
        let service = id.dropFirst("connector_".count).replacingOccurrences(of: "_", with: " ")
        return service.capitalized + " connector"
    }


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
            let mode = (row["alert_mode"] as? String).flatMap(AlertMode.init(rawValue:)) ?? .anyChange
            let until = (row["stop_after"] as? String).flatMap { ISO8601DateFormatter().date(from: $0) }
            return SourceWatcher(id: id, state: state, cadenceMinutes: cadence, dailyBudget: budget, pollsToday: polls, changesSeen: changes,
                                 lastPollUnavailable: row["last_poll_unavailable"] as? Bool ?? false, alertMode: mode, stopAfter: until,
                                 scheduleFinished: row["stop_reason"] as? String == "schedule_finished",
                                 prepareReview: row["prepare_review"] as? Bool, notificationPending: row["notification_pending"] as? Bool ?? false)
        }
        guard Set(watchers.map(\.id)).count == watchers.count else { throw invalid }
        return watchers
    }
}

public enum SourceWatcherChange: Sendable {
    case paused(Bool)
    case limits(cadenceMinutes: Int, dailyBudget: Int)
    case alertRule(SourceWatcher.AlertMode, stopAfter: Date?)
    case prepareReview(Bool)

    public static let allowedRange = 1...1440

    var requestBody: [String: Any] {
        switch self {
        case .paused(let pause): return ["paused": pause]
        case .prepareReview(let enabled): return ["prepare_review": enabled]
        case .limits(let cadence, let budget): return ["cadence_minutes": cadence, "daily_budget": budget]
        case .alertRule(let mode, let stop):
            let encoded: Any = stop.map { ISO8601DateFormatter().string(from: $0) as Any } ?? NSNull()
            return ["alert_mode": mode.rawValue, "stop_after": encoded]
        }
    }

    func isConfirmed(by watcher: SourceWatcher) -> Bool {
        switch self {
        case .prepareReview(let enabled): return watcher.prepareReview == enabled
        case .paused(true): return watcher.state == .paused
        case .paused(false): return watcher.state == .active || watcher.state == .budgetReached
        case .limits(let cadence, let budget): return watcher.cadenceMinutes == cadence && watcher.dailyBudget == budget
        case .alertRule(let mode, let stop):
            let normalized = stop.map { Date(timeIntervalSince1970: $0.timeIntervalSince1970.rounded(.down)) }
            return watcher.alertMode == mode && watcher.stopAfter == normalized
        }
    }
}
