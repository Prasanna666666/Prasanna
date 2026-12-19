import Foundation

/// A temporary read of explicitly selected parts of an X post export: no JavaScript execution, network, or account access.
public struct XArchivePreview: Sendable {
    public struct Post: Sendable, Identifiable, Equatable {
        public let id: String
        public let date: Date
        public let text: String
    }

    public enum Failure: Error { case unsupported, oversized }
    public static let maxBytes = 2 * 1024 * 1024
    public static let maxParts = 5
    public static let maxTotalBytes = 8 * 1024 * 1024
    private static let maxTotalEntries = 15_000
    public static let visibleLimit = 100
    public let posts: [Post]
    public let entries: Int
    public var omitted: Int { entries - posts.count }

    public static func read(_ file: URL) throws -> Self {
        try Task.checkCancellation()
        return try parse(SelectedFileSnapshot.read(file, maxBytes: maxBytes))
    }

    public static func readParts(_ files: [URL]) throws -> Self {
        guard (1...maxParts).contains(files.count), Set(files).count == files.count else { throw Failure.unsupported }
        var remaining = maxTotalBytes
        var parts: [Data] = []
        for file in files {
            try Task.checkCancellation()
            guard remaining > 0 else { throw Failure.oversized }
            let bytes = try SelectedFileSnapshot.read(file, maxBytes: min(maxBytes, remaining))
            remaining -= bytes.count
            parts.append(bytes)
        }
        return try parseParts(parts)
    }

    public static func parse(_ data: Data) throws -> Self { try parseParts([data]) }

    public static func parseParts(_ parts: [Data]) throws -> Self {
        guard (1...maxParts).contains(parts.count), parts.allSatisfy({ (1...maxBytes).contains($0.count) }),
              parts.reduce(0, { $0 + $1.count }) <= maxTotalBytes else { throw Failure.oversized }
        var accepted: [String: Post] = [:]
        var conflicts = Set<String>()
        var count = 0
        for part in parts {
            try Task.checkCancellation()
            let parsed = try decodePart(part)
            count += parsed.count
            guard count <= maxTotalEntries else { throw Failure.oversized }
            for id in parsed.conflicts {
                conflicts.insert(id)
                accepted[id] = nil
            }
            for post in parsed.posts.values where !conflicts.contains(post.id) {
                if let prior = accepted[post.id], prior != post {
                    conflicts.insert(post.id)
                    accepted[post.id] = nil
                } else {
                    accepted[post.id] = post
                }
            }
        }
        let sorted = accepted.values.sorted { left, right in left.date == right.date ? left.id < right.id : left.date > right.date }
        return Self(posts: sorted, entries: count)
    }

    private static func decodePart(_ data: Data) throws -> (posts: [String: Post], conflicts: Set<String>, count: Int) {
        guard (1...maxBytes).contains(data.count) else { throw Failure.oversized }
        guard let input = String(data: data, encoding: .utf8) else { throw Failure.unsupported }
        let source = input.trimmingCharacters(in: .whitespacesAndNewlines)
        let json = try jsonArray(source)
        guard let rows = try JSONSerialization.jsonObject(with: Data(json.utf8)) as? [Any] else { throw Failure.unsupported }
        guard rows.count <= 5_000 else { throw Failure.oversized }
        let dateFormat = DateFormatter()
        dateFormat.locale = Locale(identifier: "en_US_POSIX")
        dateFormat.calendar = Calendar(identifier: .gregorian)
        dateFormat.isLenient = false
        dateFormat.dateFormat = "EEE MMM dd HH:mm:ss Z yyyy"
        var accepted: [String: Post] = [:]
        var conflicts = Set<String>()
        for row in rows {
            try Task.checkCancellation()
            guard let wrapper = row as? [String: Any], let detail = wrapper["tweet"] as? [String: Any],
                  let id = detail["id_str"] as? String, id.range(of: #"\A[0-9]{1,20}\z"#, options: .regularExpression) != nil,
                  let stamp = detail["created_at"] as? String, stamp.utf8.count == 30, let date = dateFormat.date(from: stamp),
                  let text = detail["full_text"] as? String, (1...10_000).contains(text.utf8.count),
                  !text.unicodeScalars.contains(where: { $0.value < 32 && ![9, 10, 13].contains($0.value) }),
                  !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  !conflicts.contains(id) else { continue }
            let post = Post(id: id, date: date, text: text)
            if let prior = accepted[id], prior != post { conflicts.insert(id); accepted[id] = nil }
            else { accepted[id] = post }
        }
        return (accepted, conflicts, rows.count)
    }

    private static func jsonArray(_ source: String) throws -> Substring {
        if source.first == "[", source.last == "]" { return source[...] }
        // Strip a recognized data assignment, then parse only JSON. Trailing code is not accepted.
        guard let prefix = source.range(of: #"\Awindow\.YTD\.tweets\.part[0-9]{1,3}\s*=\s*"#, options: .regularExpression)
        else { throw Failure.unsupported }
        var body = source[prefix.upperBound...]
        if body.last == ";" { body = body.dropLast() }
        guard body.first == "[", body.last == "]" else { throw Failure.unsupported }
        return body
    }

    public func matching(_ draft: String, locale: Locale) -> [Post] {
        let term = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard term.unicodeScalars.count <= 150 else { return [] }
        return term.isEmpty ? posts : posts.filter { $0.text.range(of: term, options: [.caseInsensitive, .diacriticInsensitive], locale: locale) != nil }
    }
}
