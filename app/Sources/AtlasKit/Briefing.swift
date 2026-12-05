import Foundation

public struct Briefing: Sendable {
    public let generatedAt: Date
    public let sections: [Section]

    public struct Item: Identifiable, Sendable {
        public let id: String
        public let title: String
        public let urgent: Bool
        public let detail: String?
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
                      "travel_updates": "Travel updates"]
        let invalid = AtlasError.core(code: "internal_error")
        guard let area = raw["area"] as? String, let title = titles[area], let state = raw["state"] as? String else { throw invalid }
        switch state {
        case "not_permitted": return Section(id: area, title: title, notice: "Source access is off.", items: [])
        case "unavailable":
            let notice = raw["reason"] as? String == "network_off" ? "Atlas checks no network sources for this briefing." : "This source is unavailable."
            return Section(id: area, title: title, notice: notice, items: [])
        case "ready", "empty":
            guard let rows = raw["items"] as? [[String: Any]] else { throw invalid }
            let items = try rows.map(item)
            guard Set(items.map(\.id)).count == items.count else { throw invalid }
            let notice: String?
            if let counts = raw["counts"] as? [String: Int], let added = counts["added"], let edited = counts["edited"], let removed = counts["removed"] {
                notice = "\(added) added, \(edited) edited, \(removed) removed."
            } else {
                notice = items.isEmpty ? "Nothing to show for this briefing." : nil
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
        } else {
            detail = raw["at"] as? String
        }
        return Item(id: id, title: title, urgent: priority == "urgent", detail: detail)
    }
}
