import Foundation

public struct SpecialistWork: Equatable, Sendable {
    public struct Row: Identifiable, Equatable, Sendable {
        public let id: String
        public let role: String
        public let state: String
        public let checked: Bool

        public var message: String {
            switch state {
            case "queued": return "Waiting or checking"
            case "completed": return checked ? "Evidence checked" : "Check not confirmed"
            case "cancelled": return "Stopped"
            case "expired": return "Ran out of time"
            case "skipped": return "Not run"
            default: return "Couldn’t complete"
            }
        }
    }

    public let rows: [Row]

    public init?(_ raw: [String: Any], expectedTask: String) {
        guard raw["task_id"] as? String == expectedTask, let states = raw["specialists"] as? [[String: Any]],
              (1...31).contains(states.count) else { return nil }
        let roles = ["knowledge": "Knowledge", "documents": "Documents", "communications": "Communications and scheduling",
                     "finance": "Finance", "health": "Health", "travel": "Travel", "work": "Work", "home": "Home"]
        var seen = Set<String>(), found: [Row] = []
        for state in states {
            guard let source = state["source_type"] as? String, seen.insert(source).inserted,
                  let code = state["role"] as? String, let role = roles[code],
                  let status = state["state"] as? String, ["queued", "completed", "failed", "cancelled", "expired", "skipped"].contains(status),
                  let checked = state["checked"] as? Bool, !checked || status == "completed" else { return nil }
            found.append(Row(id: source, role: role, state: status, checked: checked))
        }
        rows = found
    }

    public func allowed(in sources: Set<String>) -> Bool { rows.allSatisfy { sources.contains($0.id) } }
}
