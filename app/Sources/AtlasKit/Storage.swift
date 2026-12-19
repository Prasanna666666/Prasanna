import Foundation

/// The Settings view of what Atlas keeps on this Mac (UC-044, UC-L24), from the Core's signed storage report. Everything is in plain words: the level,
/// the sizes and what Atlas is doing about it are never shown as their codes, and a code this app does not know is left out rather than shown raw.
public struct StorageView: Equatable {
    public struct Rebuild: Identifiable, Equatable {
        public let id: String
        public let state: String
        public let size: String
        public var canQueue: Bool { state == "idle" || state == "finished" }
        public var line: String {
            switch state {
            case "queued": return "Queued; waits if space or memory is low."
            case "rebuilding": return "Rebuilding local search data."
            case "finished": return "Rebuild finished."
            default: return "Available."
            }
        }
    }

    public var rebuilds: [Rebuild] = []
    public struct Row: Equatable {
        public let label: String
        public let size: String
    }

    /// One sentence: how much room is left, and whether that is enough.
    public let headline: String
    /// What Atlas holds, largest first.
    public let rows: [Row]
    /// What Atlas is doing about low space (pausing or holding back work that can wait); empty when there is room.
    public let doing: [String]
    /// What Atlas never does to make room. Always shown.
    public let never: String
    /// Whether this is low or critical: the Settings section draws attention to it.
    public let needsAttention: Bool
}

public enum StorageSummary {
    public static let never = "Atlas never deletes your originals, your questions and tasks, your permissions or your backups to make room."
    public static let overBudget = "Atlas is using more than the space set aside for it."

    static let labels: [String: String] = [
        "tasks": "Questions and tasks",
        "designation": "Your choices and paired devices",
        "owner_edits": "Your own notes, events and contacts",
        "sensitive_records": "Finance and Health records",
        "action_audit": "Record of what Atlas did",
        "indexes": "Search index (can be rebuilt)",
        "models": "Local AI model",
        "history": "Earlier versions",
        "other": "Other",
        "backups": "Backups",
    ]

    static let actions: [String: String] = [
        "pause_cache_rebuilds": "Rebuilding caches is paused until there is more room.",
        "defer_index_growth": "Atlas is indexing new items more slowly. What it already read can still be searched.",
        "pause_index_growth": "Reading new items is paused. What Atlas has already read can still be searched.",
        "defer_new_backups_to_other_volume": "New backups wait for another disk or for more room here.",
        "refuse_new_backups_here": "No new backups are made on this disk until there is more room.",
    ]

    /// Sizes in decimal units, as Finder shows them, and the same on every Mac (no locale).
    public static func size(_ bytes: Int) -> String {
        let b = Double(max(bytes, 0))
        if b < 1_000_000 { return "less than 1 MB" }
        if b < 1_000_000_000 { return "\(Int((b / 1_000_000).rounded())) MB" }
        let gb = b / 1_000_000_000
        return gb < 100 ? String(format: "%.1f GB", gb) : "\(Int(gb.rounded())) GB"
    }

    /// The view for a storage report, or nil when the report is not one this app can read.
    public static func view(_ raw: [String: Any]) -> StorageView? {
        guard let pressure = raw["pressure"] as? String, let free = raw["free_bytes"] as? Int, let total = raw["total_bytes"] as? Int else { return nil }
        let room = "\(size(free)) free of \(size(total))."
        let headline: String
        switch pressure {
        case "ok": headline = "This Mac has enough free space: \(room)"
        case "low": headline = "This Mac is running low on space: \(room) Atlas is holding back work that can wait."
        case "critical": headline = "This Mac is nearly out of space: \(room) Atlas has paused work that can wait. Free some space and it continues on its own."
        default: return nil
        }
        let categories = (raw["categories"] as? [[String: Any]] ?? []).compactMap { row -> (String, Int)? in
            guard let code = row["category"] as? String, let bytes = row["bytes"] as? Int, let label = labels[code] else { return nil }
            return (label, bytes)
        }
        let rows = categories.sorted { $0.1 == $1.1 ? $0.0 < $1.0 : $0.1 > $1.1 }.map { StorageView.Row(label: $0.0, size: size($0.1)) }
        var doing = (raw["doing"] as? [String] ?? []).compactMap { actions[$0] }
        if raw["over_budget"] as? Bool == true { doing.append(overBudget) }
        let rebuilds: [StorageView.Rebuild] = (raw["index_rebuilds"] as? [[String: Any]] ?? []).compactMap { row in
            guard let source = row["source_type"] as? String, ["documents", "mail"].contains(source),
                  let state = row["state"] as? String, ["idle", "queued", "rebuilding", "finished"].contains(state),
                  let bytes = row["bytes"] as? Int, bytes >= 0 else { return nil }
            return .init(id: source, state: state, size: size(bytes))
        }
        let unique = Set(rebuilds.map(\.id)).count == rebuilds.count ? rebuilds : []
        return StorageView(rebuilds: unique, headline: headline, rows: rows, doing: doing, never: never, needsAttention: pressure != "ok")
    }
}
