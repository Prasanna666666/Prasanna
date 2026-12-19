import Foundation

/// The owner's governed memory (UC-006, UC-028, UC-L20) from the signed owner-only `/v1/memory/*` routes. The Core sends each memory with its provenance, confidence,
/// times, expiry and the earlier values it was corrected from; this turns all of it into plain words. A code from the Core never reaches the screen, and an unknown
/// kind or level is said generically, never guessed.
public enum MemoryCategory: String, CaseIterable, Identifiable, Sendable {
    case preference, goal, priority, commitment
    case lifeContext = "life_context"

    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .preference: return "Preference"
        case .goal: return "Goal"
        case .priority: return "Priority"
        case .commitment: return "Commitment"
        case .lifeContext: return "Life context"
        }
    }
}

public struct MemoryItem: Equatable {
    public let memoryId: String
    public let version: Int
    public let text: String
    public let topic: String?
    public let category: MemoryCategory?
    public let sourceLine: String
    public let confidenceLine: String
    public let expiresAt: Date?
    public let expiresAtWire: String?
    public let expiryLine: String
    public let historyLines: [String]
    public let sourceVersions: [Int: Data]
}

public struct MemorySourceSnippet: Equatable, Sendable {
    public let label: String
    public let text: String
    public let truncated: Bool

    public init?(_ response: [String: Any], expecting fingerprint: Data) {
        guard let evidence = response["evidence"] as? [String: Any], CitationView.fingerprint(evidence) == fingerprint,
              let source = evidence["source_type"] as? String, let location = response["location"] as? [String: Any],
              let text = response["text"] as? String, !text.isEmpty, text.unicodeScalars.count <= 2_000,
              let truncated = response["truncated"] as? Bool else { return nil }
        label = SourceNames.title(source) + " · " + CitationInspector.place(location)
        self.text = text
        self.truncated = truncated
    }
}

public struct MemoryPrivacyPreview: Sendable {
    public let memoryIDs: [String]
    public let truncated: Bool
    public let snapshot: String?
    public let sourceID: String?

    public init(_ response: [String: Any], sourceID: String? = nil) throws {
        guard let ids = response["memory_ids"] as? [String], ids.count <= 100, Set(ids).count == ids.count,
              let truncated = response["truncated"] as? Bool, !truncated || ids.count == 100,
              ids.allSatisfy({ $0.range(of: "^[A-Za-z0-9_-]{8,64}$", options: .regularExpression) != nil }) else {
            throw AtlasError.core(code: "internal_error")
        }
        let stamp = response["snapshot"] as? String
        guard response["snapshot"] == nil || stamp?.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil else {
            throw AtlasError.core(code: "internal_error")
        }
        memoryIDs = ids
        self.truncated = truncated
        self.snapshot = stamp
        self.sourceID = sourceID
    }
    /// A preview can be rechecked in a different order, but any change in membership or coverage requires fresh review.
    public func matches(_ prior: Self) -> Bool {
        sourceID == prior.sourceID && snapshot == prior.snapshot && truncated == prior.truncated && Set(memoryIDs) == Set(prior.memoryIDs)
    }

}

/// Only an explicit recall prompt enters the owner-only memory path. Other questions keep their selected source scope.
public enum MemoryRecallIntent {
    public static func topic(from question: String) -> String? {
        let prompt = question.trimmingCharacters(in: .whitespacesAndNewlines)
        for prefix in ["memory:", "what do you remember about ", "what have you saved about "] {
            guard prompt.lowercased().hasPrefix(prefix) else { continue }
            let suffix = String(prompt.dropFirst(prefix.count))
                .trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: "?")))
            guard !suffix.isEmpty, suffix.unicodeScalars.count <= 200,
                  suffix.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }) else { return nil }
            return suffix
        }
        return nil
    }
    /// Used only by the explicit Saved facts button. Never falls back to Files, the model, or the web.
    public static func selectedTopic(from question: String) -> String? {
        if let explicit = topic(from: question) { return explicit }
        let prompt = question.trimmingCharacters(in: .whitespacesAndNewlines)
        let prefixes = ["what is my ", "what’s my ", "what's my ", "what was my ", "what is the ", "what are my "]
        let prefix = prefixes.first { prompt.lowercased().hasPrefix($0) }
        let raw = prefix.map { String(prompt.dropFirst($0.count)) } ?? prompt
        let query = raw.trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: "?")))
        guard !query.isEmpty, query.unicodeScalars.count <= 200,
              query.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }) else { return nil }
        return query
    }

    /// A preview for an unsent question uses exact owner-named topics, not a match in private fact text.
    public static func exactNamedMatches(_ items: [MemoryItem], topic: String) -> [MemoryItem] {
        let locale = Locale(identifier: "en_US_POSIX")
        func normalized(_ value: String) -> String {
            value.split(whereSeparator: \.isWhitespace).joined(separator: " ").folding(options: [.caseInsensitive], locale: locale)
        }
        let expected = normalized(topic)
        guard !expected.isEmpty else { return [] }
        return items.filter { $0.topic.map { normalized($0) == expected } ?? false }
    }

}

public enum MemoryOutcome {
    /// Where the fact came from, in words. The source is named by Atlas's own reference only (the Core sends no file name).
    public static func provenanceWords(_ provenance: [String: Any]?) -> String {
        switch provenance?["kind"] as? String {
        case "owner_statement": return "You told Atlas this."
        case "owner_correction": return "You corrected this."
        case "source":
            if let evidence = provenance?["evidence"] as? [String: Any],
               let type = evidence["source_type"] as? String, let hash = evidence["version_sha256"] as? String {
                let location = provenance?["location"] as? String ?? "the cited passage"
                return "You linked this to \(location) in \(SourceNames.title(type)), version \(hash.prefix(12))."
            }
            if let location = provenance?["location"] as? String, !location.isEmpty { return "Taken from one of your files (\(location))." }
            return "Taken from one of your files."
        default: return "Atlas cannot say where this came from."
        }
    }

    public static func confidenceWords(_ level: String?) -> String {
        switch level {
        case "confirmed": return "You confirmed this."
        case "likely": return "Atlas thinks this is likely, but you have not confirmed it."
        case "uncertain": return "Atlas is not sure about this."
        default: return "Atlas cannot say how sure it is."
        }
    }

    /// The day part of an ISO 8601 time, e.g. "2026-11-20" (the Core always sends a full time with its offset).
    public static func day(_ timestamp: String?) -> String? {
        guard let timestamp, timestamp.count >= 10 else { return nil }
        return String(timestamp.prefix(10))
    }

    public static func expiryWords(_ expiresAt: Any?) -> String {
        guard let day = day(expiresAt as? String) else { return "Atlas keeps this until you delete it." }
        return "Atlas forgets this on \(day)."
    }

    private static func expiryDate(_ value: Any?) -> Date? {
        guard let stamp = value as? String else { return nil }
        let formatter = ISO8601DateFormatter()
        if let date = formatter.date(from: stamp) { return date }
        formatter.formatOptions.insert(.withFractionalSeconds)
        return formatter.date(from: stamp)
    }

    /// One memory as the owner sees it; nil when the response lacks what every memory has (it fails safe instead of showing half a memory).
    public static func item(_ record: [String: Any]) -> MemoryItem? {
        guard let memoryId = record["memory_id"] as? String, let version = record["version"] as? Int, let text = record["text"] as? String else { return nil }
        let expiresAt = expiryDate(record["expires_at"])
        if let raw = record["expires_at"], !(raw is NSNull), expiresAt == nil { return nil }
        let revisions = record["history"] as? [[String: Any]] ?? []
        var sourceVersions = [Int: Data]()
        for revision in [record] + revisions {
            if let number = revision["version"] as? Int,
               let provenance = revision["provenance"] as? [String: Any],
               let evidence = provenance["evidence"] as? [String: Any],
               let identity = CitationView.fingerprint(evidence) {
                sourceVersions[number] = identity
            }
        }
        let history = revisions.compactMap { prior -> String? in
            guard let old = prior["text"] as? String else { return nil }
            let when = day(prior["replaced_at"] as? String).map { " until \($0)" } ?? ""
            return "Earlier\(when): \u{201C}\(old)\u{201D}. \(provenanceWords(prior["provenance"] as? [String: Any]))"
        }
        return MemoryItem(memoryId: memoryId, version: version, text: text, topic: record["topic"] as? String,
                          category: (record["category"] as? String).flatMap(MemoryCategory.init(rawValue:)), sourceLine: provenanceWords(record["provenance"] as? [String: Any]),
                          confidenceLine: confidenceWords(record["confidence"] as? String), expiresAt: expiresAt, expiresAtWire: record["expires_at"] as? String, expiryLine: expiryWords(record["expires_at"]), historyLines: history, sourceVersions: sourceVersions)
    }

    public static func nextSettingsCursor(_ raw: [String: Any]) -> String? {
        guard raw["truncated"] as? Bool == true, let cursor = raw["next_cursor"] as? String,
              cursor.range(of: #"\Amem-[a-f0-9]{16}:[a-f0-9]{64}\z"#, options: .regularExpression) != nil else { return nil }
        return cursor
    }

    /// The memory list (a `MemoryList`): empty when Atlas remembers nothing that matches, a note when more matched than were sent.
    public static func listing(_ response: [String: Any], at now: Date = .now) -> LoadState<[MemoryItem]> {
        guard let rows = response["items"] as? [[String: Any]] else { return .unavailable(.unknownState) }
        let parsed = rows.compactMap(item)
        if parsed.count != rows.count { return .unavailable(.unknownState) }
        // A signed response can still arrive after the timestamp it contains. Never display that value.
        let items = parsed.filter { $0.expiresAt.map { $0 > now } ?? true }
        if items.isEmpty { return .empty }
        if response["truncated"] as? Bool == true {
            let note = nextSettingsCursor(response) == nil
                ? "More memories match than are shown here. Search with more words to narrow it down."
                : "More memories match. Go to the next page to keep reviewing."
            return .partial(items, note: note)
        }
        return .loaded(items)
    }

    /// What the owner is told after deleting (a `MemoryDeletionResult`).
    public static func deletionMessage(_ receipt: [String: Any]) -> String {
        let deleted = (receipt["deleted"] as? [Any])?.count ?? 0
        let missing = (receipt["not_found"] as? [Any])?.count ?? 0
        var out = deleted == 0 ? "Nothing was deleted." : "Deleted \(deleted) memor\(deleted == 1 ? "y" : "ies") and every earlier version."
        if deleted > 0, receipt["residual_copies"] as? String == "none" { out += " No copy is kept anywhere else." }
        if missing > 0 { out += " \(missing) \(missing == 1 ? "was" : "were") already gone." }
        return out
    }

    /// One line per deletion in the audit (a `MemoryDeletionList`): when and why, never what it said.
    public static func deletionLines(_ listing: [String: Any]) -> [String] {
        let rows = listing["items"] as? [[String: Any]] ?? []
        var out = rows.map { row -> String in
            let when = day(row["deleted_at"] as? String).map { " on \($0)" } ?? ""
            switch row["reason"] as? String {
            case "expired": return "A memory was forgotten\(when) because it expired."
            case "owner_request": return "You deleted a memory\(when)."
            default: return "A memory was deleted\(when)."
            }
        }
        if out.isEmpty { out.append("No memory has been deleted.") }
        if listing["truncated"] as? Bool == true { out.append("Older deletions are not shown here.") }
        return out
    }

    /// A refused memory request in plain words.
    public static func errorMessage(_ error: Error) -> String {
        guard let atlas = error as? AtlasError else { return "Atlas could not do that." }
        guard case .core(code: let code) = atlas else { return atlas.message }
        switch code {
        case "conflict": return "This memory or its retention choice changed, or your correction matches what Atlas already has. Review it again before saving."
        case "not_found": return "Atlas no longer has that memory, or the file it should come from is not one Atlas holds."
        case "invalid_request": return "Atlas could not take that. Write the memory on one line, and choose a date in the future to forget it."
        case "forbidden": return "Only your Mac can see and change what Atlas remembers."
        default: return AtlasError.core(code: code).message
        }
    }
}

public protocol MemoryClient: AnyObject {
    func remember(_ text: String, options: [String: Any]) throws -> [String: Any]
    func searchMemory(_ query: String, sourceId: String?) throws -> [String: Any]
    func correctMemory(_ memoryId: String, expectedVersion: Int, text: String) throws -> [String: Any]
    func setReviewedMemoryExpiry(_ memoryId: String, expectedVersion: Int, expiresAt: String?, priorExpiry: String?) throws -> [String: Any]
    func deleteMemory(_ memoryIds: [String]) throws -> [String: Any]
    func memoryDeletions() throws -> [String: Any]
}

extension CoreClient: MemoryClient {}

public enum MemoryChange {
    case remember(String)
    case rememberTopic(String, topic: String)
    case rememberCategorized(String, topic: String?, category: MemoryCategory)
    case correct(MemoryItem, String)
    case expiry(MemoryItem, Date?)
    case delete(MemoryItem)
}

@MainActor
public enum MemoryRunner {
    public static func load(client: MemoryClient, query: String) async throws -> LoadState<[MemoryItem]> {
        let raw = try await Task.detached { try client.searchMemory(query, sourceId: nil) }.value
        return MemoryOutcome.listing(raw)
    }

    public static func deletions(client: MemoryClient) async throws -> [String] {
        let raw = try await Task.detached { try client.memoryDeletions() }.value
        guard raw["items"] is [[String: Any]] else { throw AtlasError.core(code: "internal_error") }
        return MemoryOutcome.deletionLines(raw)
    }

    public static func apply(client: MemoryClient, change: MemoryChange) async throws -> String {
        let raw: [String: Any]
        switch change {
        case .remember(let text):
            raw = try await Task.detached { try client.remember(text, options: [:]) }.value
            try confirm(raw)
            return "Atlas saved this memory."
        case .rememberTopic(let text, let topic):
            raw = try await Task.detached { try client.remember(text, options: ["topic": topic]) }.value
            try confirm(raw)
            guard raw["topic"] as? String == topic else { throw AtlasError.core(code: "internal_error") }
            return "Atlas saved this memory."
        case .rememberCategorized(let text, let topic, let category):
            raw = try await Task.detached {
                var options: [String: Any] = ["category": category.rawValue]
                if let topic { options["topic"] = topic }
                return try client.remember(text, options: options)
            }.value
            try confirm(raw)
            guard raw["category"] as? String == category.rawValue, raw["topic"] as? String == topic else {
                throw AtlasError.core(code: "internal_error")
            }
            return "Atlas saved this memory."
        case .correct(let item, let text):
            raw = try await Task.detached { try client.correctMemory(item.memoryId, expectedVersion: item.version, text: text) }.value
            try confirm(raw, id: item.memoryId, version: item.version + 1)
            return "Atlas saved your correction."
        case .expiry(let item, let date):
            let expires = date?.ISO8601Format()
            raw = try await Task.detached { try client.setReviewedMemoryExpiry(item.memoryId, expectedVersion: item.version, expiresAt: expires, priorExpiry: item.expiresAtWire) }.value
            try confirm(raw, id: item.memoryId, version: item.version)
            guard let record = MemoryOutcome.item(raw), record.expiresAt?.ISO8601Format() == expires else {
                throw AtlasError.core(code: "internal_error")
            }
            return "Atlas saved your retention choice."
        case .delete(let item):
            raw = try await Task.detached { try client.deleteMemory([item.memoryId]) }.value
            guard let deleted = raw["deleted"] as? [String], let missing = raw["not_found"] as? [String], deleted + missing == [item.memoryId] else {
                throw AtlasError.core(code: "internal_error")
            }
            return MemoryOutcome.deletionMessage(raw)
        }
    }

    private static func confirm(_ raw: [String: Any], id: String? = nil, version: Int? = nil) throws {
        guard let record = MemoryOutcome.item(raw), id.map({ $0 == record.memoryId }) ?? true, version.map({ $0 == record.version }) ?? true else {
            throw AtlasError.core(code: "internal_error")
        }
    }
}
