import Foundation

/// "What changed since I last looked?" (UC-005): the Core's signed change summary in plain words. Counts and the titles of the owner's own records,
/// the kind of source for indexed items; never a code, an id or a source's text. The Core computes everything; this only words it.
public struct ChangeSummary: Equatable, Sendable {
    public struct RecordChange: Equatable, Sendable {
        public let id: String
        public let domain: String
        public let change: String
        public let title: String
        public let at: String
    }

    public struct SourceChange: Equatable, Sendable {
        public let sourceID: String
        public let sourceType: String
        public let change: String
        public let dated: String?
    }

    public let state: String
    public let since: String?
    public let throughSeq: Int
    public let sourcesDigest: String
    public let added: Int
    public let edited: Int
    public let removed: Int
    public let records: [RecordChange]
    public let sources: [SourceChange]
    public let notChecked: [String]
    public let truncated: Bool

    /// Nil when the reply is not a change summary (a missing required field), so nothing is shown from a malformed reply.
    public init?(_ json: [String: Any]) {
        guard let state = json["state"] as? String, let seq = json["through_seq"] as? Int, let digest = json["sources_digest"] as? String,
              let counts = json["counts"] as? [String: Any], let added = counts["added"] as? Int, let edited = counts["edited"] as? Int,
              let removed = counts["removed"] as? Int else { return nil }
        self.state = state
        self.since = json["since"] as? String
        self.throughSeq = seq
        self.sourcesDigest = digest
        self.added = added
        self.edited = edited
        self.removed = removed
        self.records = (json["records"] as? [[String: Any]] ?? []).compactMap { r in
            guard let id = r["id"] as? String, let domain = r["domain"] as? String, let change = r["change"] as? String,
                  let title = r["title"] as? String, let at = r["at"] as? String else { return nil }
            return RecordChange(id: id, domain: domain, change: change, title: title, at: at)
        }
        self.sources = (json["sources"] as? [[String: Any]] ?? []).compactMap { s in
            guard let id = s["source_id"] as? String, let type = s["source_type"] as? String, let change = s["change"] as? String else { return nil }
            return SourceChange(sourceID: id, sourceType: type, change: change, dated: s["dated"] as? String)
        }
        self.notChecked = json["not_checked"] as? [String] ?? []
        self.truncated = json["truncated"] as? Bool ?? false
    }

    /// The body to send when the owner says "I have seen these": exactly the summary that was shown.
    public var seenRequest: [String: Any] { ["through_seq": throughSeq, "sources_digest": sourcesDigest] }

    static func kind(_ type: String) -> String {
        switch type {
        case "documents": return "document"
        case "mail": return "email"
        case "calendar": return "calendar event"
        case "contacts": return "contact"
        case "notes": return "note"
        case "travel": return "trip"
        case "inventory", "admin", "projects", "commitments", "groceries": return "item"
        default: return "item"
        }
    }

    static func verb(_ change: String) -> String {
        switch change {
        case "added": return "New"
        case "edited": return "Changed"
        case "removed": return "Removed"
        default: return "Changed"
        }
    }

    /// The headline: what to say first.
    public static func isChangeQuestion(_ question: String) -> Bool {
        let prompt = question.lowercased().trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: "?")))
        return ["what changed", "what has changed", "what changed since i last looked"].contains(prompt)
    }

    public var headline: String {
        switch state {
        case "no_baseline": return "Atlas has nothing to compare with yet. Mark this as seen, and next time Atlas tells you what changed since."
        case "no_changes": return notChecked.isEmpty ? "Nothing has changed since you last looked." : "No changes in what Atlas could check."
        default:
            let parts = [(added, "new"), (edited, "changed"), (removed, "removed")].filter { $0.0 > 0 }.map { "\($0.0) \($0.1)" }
            return "Since you last looked: " + parts.joined(separator: ", ") + "."
        }
    }

    /// One line per change, in plain words, then what was not checked and whether the list was cut short.
    public var lines: [String] {
        var out = records.map { "\(Self.verb($0.change)) \(Self.kind($0.domain)): “\($0.title)”" }
        out += sources.map { row in
            let when = row.dated.flatMap { value in value.count >= 10 ? String(value.prefix(10)) : nil }
            let date = when.map { " (source dated \($0))" } ?? ""
            return "\(Self.verb(row.change)) \(Self.kind(row.sourceType))" + date
        }
        if !notChecked.isEmpty {
            out.append("Not checked now: " + notChecked.map { Self.kind($0) + "s" }.joined(separator: ", ") + ".")
        }
        if truncated { out.append("There are more changes than shown here.") }
        return out
    }
}

public struct ChangePage: Sendable {
    public let summary: ChangeSummary
    public let nextPage: String?
    let receipt: String?

    public var canAcknowledge: Bool { receipt != nil }

    init?(_ response: [String: Any]) {
        guard let raw = response["summary"] as? [String: Any], let summary = ChangeSummary(raw) else { return nil }
        let next = response["next_page"] as? String
        let receipt = response["seen_receipt"] as? String
        guard (next != nil) == summary.truncated, (receipt != nil) != summary.truncated else { return nil }
        self.summary = summary
        nextPage = next
        self.receipt = receipt
    }
}

/// When the sources an answer cites state different figures for the same thing (UC-010): every figure, with where it is from, and no preference.
public enum SourceConflicts {
    public static func lines(_ envelope: [String: Any]) -> [String] {
        guard let conflicts = envelope["conflicts"] as? [[String: Any]], !conflicts.isEmpty else { return [] }
        var out = ["Your sources disagree. Atlas shows each figure and does not choose between them."]
        for conflict in conflicts {
            for figure in conflict["figures"] as? [[String: Any]] ?? [] {
                guard let value = figure["value"] as? Double, let citation = figure["citation"] as? Int else { continue }
                let kind = ChangeSummary.kind(figure["source_type"] as? String ?? "")
                let date = (figure["dated"] as? String).map { ", dated " + String($0.prefix(10)) } ?? ""
                out.append(String(format: "%.2f", value) + " in source \(citation + 1) (a \(kind)\(date))")
            }
        }
        return out
    }
}
