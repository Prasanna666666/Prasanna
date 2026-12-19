import CryptoKit
import Foundation

public struct PhotoTimeline: Equatable, Sendable {
    public struct Row: Identifiable, Equatable, Sendable {
        public let id: String
        public let takenAt: Date
        public let month: String
        public let day: String
        public let kind: String
        public let size: String?
        public let favourite: Bool

        public init(id: String, takenAt: Date, month: String, day: String, kind: String, size: String?, favourite: Bool) {
            self.id = id
            self.takenAt = takenAt
            self.month = month
            self.day = day
            self.kind = kind
            self.size = size
            self.favourite = favourite
        }
    }

    public struct Month: Identifiable, Equatable, Sendable {
        public let id: String
        public let photos: Int
        public let videos: Int
    }

    public let total: Int
    public let rows: [Row]
    public let months: [Month]
    public var offset = 0
    public var next: String? = nil
    public var previous: String? = nil

    public func matches(month: String, kind: String, favourites: Bool) -> Bool {
        rows.allSatisfy {
            (month.isEmpty || $0.month == month) && (kind.isEmpty || $0.kind == kind)
                && (!favourites || $0.favourite)
        } && months.allSatisfy {
            (month.isEmpty || $0.id == month) && (kind != "photo" || $0.videos == 0) && (kind != "video" || $0.photos == 0)
        }
    }

    /// Reproduce the Core's opaque token locally, without passing a Photos identifier over IPC.
    public static func previewID(localIdentifier: String) -> String? {
        guard !localIdentifier.isEmpty else { return nil }
        let digest = SHA256.hash(data: Data(localIdentifier.utf8)).map { String(format: "%02x", $0) }.joined()
        return "p" + SHA256.hash(data: Data(("pho-" + digest).utf8)).prefix(12).map { String(format: "%02x", $0) }.joined()
    }

    /// Candidates occupy exactly one UTC second, including during local clock changes.
    public static func identityWindow(for row: Row) -> Range<Date> {
        row.takenAt..<row.takenAt.addingTimeInterval(1)
    }

    public static func decode(_ raw: [String: Any]) throws -> Self {
        let offset = raw["offset"] as? Int ?? 0
        guard raw["state"] as? String == "metadata_snapshot", let total = raw["total_in_snapshot"] as? Int,
              (0...5000).contains(total), let items = raw["latest"] as? [[String: Any]], offset >= 0, offset <= total, items.count == min(total - offset, 100),
              let groups = raw["months"] as? [[String: Any]], groups.count <= 36 else { throw AtlasError.core(code: "internal_error") }
        let clock = ISO8601DateFormatter()
        let rows: [Row] = try items.map { item in
            guard let id = item["id"] as? String, let stamp = item["taken_at"] as? String, stamp.count >= 10,
                  (stamp.hasSuffix("+00:00") || stamp.hasSuffix("Z")), let takenAt = clock.date(from: stamp), let kind = item["kind"] as? String, ["photo", "video"].contains(kind),
                  let favourite = item["favourite"] as? Bool else { throw AtlasError.core(code: "internal_error") }
            return .init(id: id, takenAt: takenAt, month: String(stamp.prefix(7)), day: String(stamp.prefix(10)), kind: kind, size: item["size"] as? String, favourite: favourite)
        }
        let months: [Month] = try groups.map { group in
            guard let id = group["month"] as? String, let photos = group["photos"] as? Int, let videos = group["videos"] as? Int,
                  (0...total).contains(photos), (0...total).contains(videos) else { throw AtlasError.core(code: "internal_error") }
            return .init(id: id, photos: photos, videos: videos)
        }
        guard Set(rows.map(\.id)).count == rows.count, Set(months.map(\.id)).count == months.count,
              months.reduce(0, { $0 + $1.photos + $1.videos }) <= total else { throw AtlasError.core(code: "internal_error") }
        let next = raw["next_cursor"] as? String, previous = raw["previous_cursor"] as? String
        guard [next, previous].compactMap({ $0 }).allSatisfy({
            $0.range(of: #"\A(0|[1-9][0-9]{0,3}):[a-f0-9]{64}\z"#, options: .regularExpression) != nil
        }), offset == 0 || previous != nil else { throw AtlasError.core(code: "internal_error") }
        return Self(total: total, rows: rows, months: months, offset: offset, next: next, previous: previous)
    }
}
