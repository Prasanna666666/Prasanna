import Foundation

public struct SourceAccessHistory: Equatable, Sendable {
    public struct Row: Identifiable, Equatable, Sendable {
        public let id: Int
        public let source: String
        public let date: Date
        public let label: String
    }

    public let entries: [Row]
    public let hasEarlier: Bool

    public static func date(_ value: Any?) -> Date? {
        guard let text = value as? String else { return nil }
        let decoder = ISO8601DateFormatter()
        if let date = decoder.date(from: text) { return date }
        decoder.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return decoder.date(from: text)
    }

    public static func decode(_ raw: [String: Any]) throws -> Self {
        guard let rows = raw["entries"] as? [[String: Any]], rows.count <= 30, let earlier = raw["has_earlier"] as? Bool
        else { throw AtlasError.core(code: "internal_error") }
        let actions = ["enabled": "Access allowed", "declined": "Access declined", "withdrawn": "You turned access off",
                       "system_withdrawal": "macOS withdrew access", "expired": "Access expired", "cache_cleared": "Atlas cleared its local cache"]
        let entries: [Row] = try rows.map { row in
            guard let id = row["id"] as? Int, id > 0, let source = row["source_type"] as? String,
                  let stamp = date(row["at"]), let event = row["event"] as? String, let label = actions[event]
            else { throw AtlasError.core(code: "internal_error") }
            return Row(id: id, source: SourceNames.title(source), date: stamp, label: label)
        }
        let ids = entries.map(\.id)
        guard Set(ids).count == ids.count, ids.sorted(by: >) == ids else { throw AtlasError.core(code: "internal_error") }
        return Self(entries: entries, hasEarlier: earlier)
    }
}
