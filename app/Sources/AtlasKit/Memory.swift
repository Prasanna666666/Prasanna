import Foundation

/// The owner's governed memory (UC-006, UC-028, UC-L20) from the signed owner-only `/v1/memory/*` routes. The Core sends each memory with its provenance, confidence,
/// times, expiry and the earlier values it was corrected from; this turns all of it into plain words. A code from the Core never reaches the screen, and an unknown
/// kind or level is said generically, never guessed.
public struct MemoryItem: Equatable {
    public let memoryId: String
    public let version: Int
    public let text: String
    public let sourceLine: String
    public let confidenceLine: String
    public let expiryLine: String
    public let historyLines: [String]
}

public enum MemoryOutcome {
    /// Where the fact came from, in words. The source is named by Atlas's own reference only (the Core sends no file name).
    public static func provenanceWords(_ provenance: [String: Any]?) -> String {
        switch provenance?["kind"] as? String {
        case "owner_statement": return "You told Atlas this."
        case "owner_correction": return "You corrected this."
        case "source":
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

    /// One memory as the owner sees it; nil when the response lacks what every memory has (it fails safe instead of showing half a memory).
    public static func item(_ record: [String: Any]) -> MemoryItem? {
        guard let memoryId = record["memory_id"] as? String, let version = record["version"] as? Int, let text = record["text"] as? String else { return nil }
        let history = (record["history"] as? [[String: Any]] ?? []).compactMap { prior -> String? in
            guard let old = prior["text"] as? String else { return nil }
            let when = day(prior["replaced_at"] as? String).map { " until \($0)" } ?? ""
            return "Earlier\(when): \u{201C}\(old)\u{201D}. \(provenanceWords(prior["provenance"] as? [String: Any]))"
        }
        return MemoryItem(memoryId: memoryId, version: version, text: text, sourceLine: provenanceWords(record["provenance"] as? [String: Any]),
                          confidenceLine: confidenceWords(record["confidence"] as? String), expiryLine: expiryWords(record["expires_at"]), historyLines: history)
    }

    /// The memory list (a `MemoryList`): empty when Atlas remembers nothing that matches, a note when more matched than were sent.
    public static func listing(_ response: [String: Any]) -> LoadState<[MemoryItem]> {
        guard let rows = response["items"] as? [[String: Any]] else { return .unavailable(.unknownState) }
        let items = rows.compactMap(item)
        if items.count != rows.count { return .unavailable(.unknownState) }
        if items.isEmpty { return .empty }
        if response["truncated"] as? Bool == true { return .partial(items, note: "More memories match than are shown here. Search with more words to narrow it down.") }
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
        case "conflict": return "This memory changed since you looked at it, or the correction is the same as what Atlas already has. Look at it again, then correct it."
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
    func setMemoryExpiry(_ memoryId: String, expectedVersion: Int, expiresAt: String?) throws -> [String: Any]
    func deleteMemory(_ memoryIds: [String]) throws -> [String: Any]
    func memoryDeletions() throws -> [String: Any]
}

extension CoreClient: MemoryClient {}

public enum MemoryChange {
    case remember(String)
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
        case .correct(let item, let text):
            raw = try await Task.detached { try client.correctMemory(item.memoryId, expectedVersion: item.version, text: text) }.value
            try confirm(raw, id: item.memoryId, version: item.version + 1)
            return "Atlas saved your correction."
        case .expiry(let item, let date):
            let expires = date?.ISO8601Format()
            raw = try await Task.detached { try client.setMemoryExpiry(item.memoryId, expectedVersion: item.version, expiresAt: expires) }.value
            try confirm(raw, id: item.memoryId, version: item.version)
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
