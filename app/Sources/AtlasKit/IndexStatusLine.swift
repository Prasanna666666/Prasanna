import Foundation

/// The Settings line for what Atlas has read (S4-X05). Plain words for every state the Core reports, never the state's code, and when the disk is
/// nearly full it says so: nothing new is taken in, what is indexed is still searched, nothing is deleted, and it continues on its own.
public enum IndexStatusLine {
    public static let diskPressure = "Atlas has paused reading new items because this Mac is nearly out of space. What it has already read can still be searched, and nothing was deleted. Free some space and Atlas continues on its own."

    static func folderLimit(_ value: Int) -> String {
        "This scan reached a file or directory limit. The current file limit is \(value.formatted()) items. Raise it in Settings or choose a smaller Documents folder."
    }

    static func calendarWindow(_ window: [String: String]?) -> String? {
        guard let start = window?["starts_at"], let end = window?["ends_at"] else { return nil }
        let parser = ISO8601DateFormatter()
        guard let first = parser.date(from: start), let through = parser.date(from: end), first < through else { return nil }
        return "The Calendar scan looked between \(start.prefix(10)) and \(end.prefix(10)) (UTC), not across the whole calendar."
    }

    public static func text(_ status: [String: Any]) -> String {
        let indexed = status["indexed"] as? Int ?? 0
        let counts = (status["total"] as? Int).map { "Read \(indexed) of \($0)." } ?? "Read \(indexed)."
        if status["paused"] as? String == "disk_pressure" { return counts + " " + diskPressure }
        let sources = status["sources"] as? [[String: Any]] ?? []
        let limited = sources.contains { $0["coverage_limited"] as? Bool == true }
        switch status["state"] as? String {
        case "idle":
            // Older Cores can report idle even when some formats were not read.
            if let total = status["total"] as? Int, indexed < total { return counts + " Some items could not be read." }
            return counts + " Up to date."
        case "building", "rebuilding": return counts + " Still reading your sources."
        case "needs_attention":
            if limited { return counts + " Some sources limit how much Atlas can read." }
            return counts + " Some items could not be read."
        default: return counts
        }
    }
}

public struct IndexSourceProgress: Identifiable, Equatable {
    public let id: String
    public let indexed: Int
    public let total: Int
    public let pending: Int
    public let newest: Date?
    public let state: String
    public var coverageLimited = false
    public var listingLimit: Int?
    public var calendarRange: String?

    public var line: String {
        if coverageLimited {
            let suffix = pending > 0 ? " \(pending) queued." : ""
            let explanation = calendarRange ?? listingLimit.map(IndexStatusLine.folderLimit) ?? "The full source wasn’t read."
            return "Read \(indexed) of \(total) records in the available range. " + explanation + suffix
        }
        switch state {
        case "building": return "Read \(indexed) of \(total) found so far. \(pending) queued."
        case "needs_attention": return "Read \(indexed) of \(total). Some items need attention."
        default: return "Read \(indexed) of \(total)."
        }
    }

    public static func rows(_ status: [String: Any], permitted: Set<String>) -> [Self] {
        var seen = Set<String>()
        return (status["sources"] as? [[String: Any]] ?? []).compactMap { row in
            guard let type = row["source_type"] as? String, permitted.contains(type), seen.insert(type).inserted,
                  let indexed = row["indexed"] as? Int, let total = row["total"] as? Int, let pending = row["pending"] as? Int,
                  total >= 0, (0...total).contains(indexed), (0...total).contains(pending),
                  let state = row["state"] as? String, ["building", "idle", "needs_attention"].contains(state) else { return nil }
            let limited = row["coverage_limited"] as? Bool == true
            let cap = row["listing_limit"] as? Int
            return Self(id: type, indexed: indexed, total: total, pending: pending,
                        newest: indexed > 0 ? SourceAccessHistory.date(row["newest_indexed"]) : nil, state: state,
                        coverageLimited: limited, listingLimit: limited && type == "documents" && (cap ?? 0) > 0 ? cap : nil,
                        calendarRange: limited && type == "calendar" ? IndexStatusLine.calendarWindow(row["coverage_window"] as? [String: String]) : nil)
        }
    }
}
