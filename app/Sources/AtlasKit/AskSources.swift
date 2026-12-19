import Foundation

/// A one-question choice within current grants, not a way to grant access. Restricted sources are never selected by default.
public struct AskSources: Equatable {
    private static let privateTypes = Set(["finance", "health"])
    public static func isPrivateType(_ kind: String) -> Bool { privateTypes.contains(kind) }
    private var overrides: [String: Bool] = [:]
    private var selectNewByDefault = true

    public init() {}

    /// Carry a reviewed choice to a different screen without adding any newly available sources.
    public init(only selected: [String]) {
        selectNewByDefault = false
        for source in selected { overrides[source] = true }
    }

    public func selected(within available: [String], documentReview: Bool = false) -> [String] {
        var seen = Set<String>()
        return available.filter { type in
            guard seen.insert(type).inserted else { return false }
            if documentReview { return type == "documents" || type == "mail" }
            return overrides[type] ?? (selectNewByDefault && !Self.privateTypes.contains(type))
        }
    }

    public mutating func set(_ source: String, included: Bool, within available: [String]) {
        guard available.contains(source) else { return }
        overrides[source] = included
    }

    /// Reconcile a reviewed draft against exact surviving grants. A new or renewed grant never joins
    /// that draft automatically, and a private grant must be chosen again by the owner.
    public static func preservingDraft(_ selected: [String], before: [[String: Any]], after: [[String: Any]]) -> Self {
        func uniqueIDs(_ grants: [[String: Any]], for source: String) -> [String] {
            grants.compactMap { row in row["source_type"] as? String == source ? row["grant_id"] as? String : nil }
        }
        let retained = selected.filter { source in
            guard !isPrivateType(source) else { return false }
            let old = uniqueIDs(before, for: source), current = uniqueIDs(after, for: source)
            return old.count == 1 && old == current
        }
        return Self(only: retained)
    }

    public mutating func reset() { self = AskSources() }
}


/// A sensitive selection belongs to the literal reviewed draft and to one exact grant generation.
/// Deliberately unrelated editor changes and grant renewals cannot expand the next question.
public struct PrivateAskBinding: Equatable {
    private let draft: String
    private let grantID: String

    public init?(draft: String, grantID: String?) {
        guard !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              let grantID, !grantID.isEmpty else { return nil }
        self.draft = draft
        self.grantID = grantID
    }

    public func permits(draft: String, grantID: String?) -> Bool {
        self.draft == draft && self.grantID == grantID
    }
}

/// The task API counts Unicode scalar values, not bytes or displayed grapheme clusters.
public enum AskDraft {
    public static let maxCharacters = 4000

    public static func trimmed(_ input: String) -> String {
        input.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    public static func isTooLong(_ input: String) -> Bool {
        trimmed(input).unicodeScalars.count > maxCharacters
    }

    public static func accepted(_ input: String) -> String? {
        let text = trimmed(input)
        return !text.isEmpty && text.unicodeScalars.count <= maxCharacters ? text : nil
    }

    public static var tooLongMessage: String {
        "This question is longer than \(maxCharacters) characters. Shorten it to send. Your draft is still here."
    }
}
