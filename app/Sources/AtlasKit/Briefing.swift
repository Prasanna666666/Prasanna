import Foundation

public struct Briefing: Sendable {
    public let generatedAt: Date
    public let sections: [Section]

    public struct Item: Identifiable, Sendable {
        public let id: String
        public let title: String
        public let urgent: Bool
        public let detail: String?
        public let previouslyShown: Bool
    }

    public struct Section: Identifiable, Sendable {
        public let id: String
        public let title: String
        public let notice: String?
        public let items: [Item]
    }

    static func decodeLatest(_ response: [String: Any]) throws -> Briefing? {
        let invalid = AtlasError.core(code: "internal_error")
        if response["latest"] is NSNull { return nil }
        guard let latest = response["latest"] as? [String: Any],
              let generated = latest["generated_at"] as? String,
              let date = ISO8601DateFormatter().date(from: generated),
              let sections = latest["sections"] as? [[String: Any]] else { throw invalid }
        let mapped = try sections.map(section)
        guard Set(mapped.map(\.id)).count == mapped.count else { throw invalid }
        return Briefing(generatedAt: date, sections: mapped)
    }

    private static func section(_ raw: [String: Any]) throws -> Section {
        let titles = ["attention": "Needs attention", "deadlines": "Deadlines", "travel": "Upcoming travel",
                      "unusual_expenses": "Unusual expenses", "changes": "Source changes", "weather": "Weather",
                      "travel_updates": "Travel updates", "planned_bills": "Planned bills to review", "priority_mail": "Email you marked",
                      "connected_weather": "Reported weather", "connected_travel_updates": "Reported travel changes"]
        let invalid = AtlasError.core(code: "internal_error")
        guard let area = raw["area"] as? String, let title = titles[area], let state = raw["state"] as? String else { throw invalid }
        switch state {
        case "not_permitted": return Section(id: area, title: title, notice: "Source access is off.", items: [])
        case "unavailable":
            let notice: String
            switch raw["reason"] as? String {
            case "network_off": notice = "This briefing doesn’t use a connected service for this section."
            case "unconfirmed": notice = "No current report could be confirmed."
            default: notice = "This source is unavailable."
            }
            return Section(id: area, title: title, notice: notice, items: [])
        case "ready", "empty":
            guard let rows = raw["items"] as? [[String: Any]] else { throw invalid }
            let items = try rows.map(item)
            guard Set(items.map(\.id)).count == items.count else { throw invalid }
            let notice: String?
            if let counts = raw["counts"] as? [String: Int], let added = counts["added"], let edited = counts["edited"], let removed = counts["removed"] {
                notice = "\(added) added, \(edited) edited, \(removed) removed."
            } else {
                var changes: [String] = []
                if let count = raw["resolved"] as? Int, count > 0 {
                    changes.append(count == 1 ? "One earlier item is no longer listed." : "\(count) earlier items are no longer listed.")
                }
                if let count = raw["already_reported"] as? Int, count > 0 {
                    changes.append(count == 1 ? "One item was shown in a previous briefing." : "\(count) items were shown in previous briefings.")
                }
                notice = changes.isEmpty ? (items.isEmpty ? "Nothing to show for this briefing." : nil) : changes.joined(separator: " ")
            }
            return Section(id: area, title: title, notice: notice, items: items)
        default: throw invalid
        }
    }

    private static func item(_ raw: [String: Any]) throws -> Item {
        guard let id = raw["id"] as? String, let title = raw["title"] as? String, !id.isEmpty,
              let priority = raw["priority"] as? String, ["normal", "urgent"].contains(priority) else {
            throw AtlasError.core(code: "internal_error")
        }
        let detail: String?
        if let amount = raw["amount"] as? String, let typical = raw["typical"] as? String {
            let currency = (raw["currency"] as? String).flatMap { $0.isEmpty ? nil : " \($0)" } ?? ""
            detail = "\(amount)\(currency). Typical: \(typical)\(currency)."
        } else if raw["kind"] as? String == "bill_due", let day = raw["at"] as? String {
            detail = "Date you entered: " + day
        } else {
            detail = raw["at"] as? String
        }
        return Item(id: id, title: title, urgent: priority == "urgent", detail: detail, previouslyShown: raw["new"] as? Bool == false)
    }
}
