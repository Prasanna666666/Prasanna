import Foundation

public struct MedicationLog: Equatable, Sendable {
    public struct Entry: Identifiable, Equatable, Sendable {
        public let id: String
        public let recordedAt: Date
        public let name: String
        public let note: String
    }

    public struct Summary: Equatable, Sendable, Identifiable {
        public let label: String
        public let latestRecordedAt: Date
        public let noteCount: Int
        public var id: String { label }
    }

    /// Groups the entries presently loaded by their exact owner-entered label.
    /// A note is not a dose, and neither aliases nor medication equivalence are inferred.
    public var summary: [Summary] {
        Dictionary(grouping: entries, by: \.name).compactMap { label, notes in
            guard let latest = notes.map(\.recordedAt).max() else { return nil }
            return Summary(label: label, latestRecordedAt: latest, noteCount: notes.count)
        }.sorted { left, right in
            left.latestRecordedAt == right.latestRecordedAt ? left.label < right.label : left.latestRecordedAt > right.latestRecordedAt
        }
    }

    public let entries: [Entry]
    public let hasEarlier: Bool

    public func appending(_ earlier: Self) throws -> Self {
        guard hasEarlier, !earlier.entries.isEmpty,
              Set(entries.map(\.id)).isDisjoint(with: earlier.entries.map(\.id)),
              let last = entries.last, let first = earlier.entries.first,
              last.recordedAt > first.recordedAt || (last.recordedAt == first.recordedAt && last.id > first.id)
        else { throw AtlasError.core(code: "invalid_request") }
        return .init(entries: entries + earlier.entries, hasEarlier: earlier.hasEarlier)
    }

    public static func decode(_ raw: [String: Any]) throws -> Self {
        guard let rows = raw["entries"] as? [[String: String]], rows.count <= 50, let hasEarlier = raw["has_earlier"] as? Bool,
              !hasEarlier || rows.count == 50 else { throw AtlasError.core(code: "internal_error") }
        let clock = ISO8601DateFormatter()
        let entries: [Entry] = try rows.map { row in
            guard let id = row["id"], !id.isEmpty, let name = row["name"], !name.isEmpty,
                  let stamp = row["recorded_at"], let date = clock.date(from: stamp), let note = row["note"]
            else { throw AtlasError.core(code: "internal_error") }
            return .init(id: id, recordedAt: date, name: name, note: note)
        }
        guard Set(entries.map(\.id)).count == entries.count else { throw AtlasError.core(code: "internal_error") }
        return Self(entries: entries, hasEarlier: hasEarlier)
    }
}
