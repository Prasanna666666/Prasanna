import Foundation

/// One bulk change to the owner's own records (UC-035): previewed first, then run on exactly the previewed set, then undone as a whole.
/// The Core does the work and the binding; this type turns its answers into what the owner reads, in plain words and never a raw code.
public enum BulkKind: String {
    case archive, rename
    case setField = "set_field"

    public func verb(count: Int, domain: OwnDomain) -> String {
        let noun = BulkChange.noun(count: count, domain: domain)
        switch self {
        case .archive: return "Archive \(count) \(noun)"
        case .rename: return "Rename \(count) \(noun)"
        case .setField: return "Change \(count) \(noun)"
        }
    }
}

public struct BulkPreviewItem: Identifiable, Equatable {
    public let id: String
    public let title: String
    public let before: String?
    public let after: String?

    /// The row the owner checks before confirming: what it is now and what it will be.
    public var line: String {
        if let before, let after { return "\(before.isEmpty ? "(empty)" : before) → \(after.isEmpty ? "(empty)" : after)" }
        return title
    }
}

public struct BulkPreview: Equatable {
    public let previewID: String
    public let setDigest: String
    public let domain: OwnDomain
    public let kind: BulkKind
    public let field: String?
    public let count: Int
    public let items: [BulkPreviewItem]
    public let leftAlone: [(id: String, reason: String)]

    public static func == (a: BulkPreview, b: BulkPreview) -> Bool {
        a.previewID == b.previewID && a.setDigest == b.setDigest && a.field == b.field && a.count == b.count && a.items == b.items && a.leftAlone.map(\.id) == b.leftAlone.map(\.id)
    }

    /// The confirm button's words: the exact count, so the owner confirms what they were shown.
    public var confirmTitle: String { kind.verb(count: count, domain: domain) }

    /// Nothing to confirm when the change would not change anything.
    public var canConfirm: Bool { count > 0 }

    /// The preview must account for exactly the selected records in the requested area.
    public func matches(domain: OwnDomain, kind: BulkKind, selected: Set<String>, change: [String: String] = [:]) -> Bool {
        let accountedFor = items.map(\.id) + leftAlone.map(\.id)
        guard self.domain == domain, self.kind == kind, accountedFor.count == selected.count, Set(accountedFor) == selected else { return false }
        if kind == .setField {
            guard let field, let requested = change["field"], field == requested, let value = change["value"] else { return false }
            return items.allSatisfy { $0.after == value }
        }
        return field == nil
    }

    /// The body of the execute request: exactly the preview it confirms.
    public var executeBody: [String: Any] { ["preview_id": previewID, "set_digest": setDigest, "count": count] }

    static let leftAloneReasons: [String: String] = [
        "not_found": "It no longer exists.",
        "no_change": "It would not change.",
        "invalid": "The change would leave it without a usable value.",
    ]

    public static func from(_ response: [String: Any]) -> BulkPreview? {
        guard let previewID = response["preview_id"] as? String, let digest = response["set_digest"] as? String,
              let domain = OwnDomain(rawValue: response["domain"] as? String ?? ""), let kind = BulkKind(rawValue: response["kind"] as? String ?? ""),
              let count = response["count"] as? Int, let rows = response["items"] as? [[String: Any]] else { return nil }
        let items: [BulkPreviewItem] = rows.compactMap { row in
            guard let id = row["id"] as? String, let title = row["title"] as? String else { return nil }
            return BulkPreviewItem(id: id, title: title, before: row["before"] as? String, after: row["after"] as? String)
        }
        guard items.count == count else { return nil }  // a preview whose list and count disagree is not shown as confirmable
        let alone = (response["not_affected"] as? [[String: Any]] ?? []).compactMap { row -> (id: String, reason: String)? in
            guard let id = row["id"] as? String else { return nil }
            return (id: id, reason: leftAloneReasons[row["code"] as? String ?? ""] ?? "It will be left as it is.")
        }
        let field = response["field"] as? String
        guard kind != .setField || field != nil else { return nil }
        return BulkPreview(previewID: previewID, setDigest: digest, domain: domain, kind: kind, field: field, count: count, items: items, leftAlone: alone)
    }
}

/// What the owner is told after a bulk change or its undo, item by item, honestly.
public enum BulkChange {
    static func noun(count: Int, domain: OwnDomain) -> String {
        switch domain {
        case .calendar: return count == 1 ? "event" : "events"
        case .contacts: return count == 1 ? "contact" : "contacts"
        case .notes: return count == 1 ? "note" : "notes"
        case .travel: return count == 1 ? "trip" : "trips"
        case .inventory, .admin, .projects, .commitments, .groceries: return count == 1 ? "item" : "items"
        }
    }

    static let refusals: [String: String] = [
        "preview_stale": "Some of these changed since you looked. Nothing was changed. Look again before you confirm.",
        "preview_used": "This change was already confirmed once. Look again to make another.",
        "preview_expired": "This preview is too old. Nothing was changed. Look again before you confirm.",
        "preview_mismatch": "That is not the change you were shown. Nothing was changed.",
        "unknown_preview": "Atlas no longer has this preview. Nothing was changed. Look again before you confirm.",
        "nothing_to_change": "None of these would change, so nothing was done.",
        "already_undone": "This was already undone.",
        "unknown_bulk": "Atlas cannot find that change to undo.",
    ]

    /// Confirm only the effects in the durable receipt; never treat an unknown or mismatched reply as a failed write.
    public static func recovered(_ response: [String: Any], preview: BulkPreview) -> (text: String, bulkID: String?)? {
        guard response["status"] as? String == "recorded", response["bulk_id"] as? String == preview.previewID,
              let ids = response["confirmed_ids"] as? [String], Set(ids).count == ids.count,
              Set(ids).isSubset(of: Set(preview.items.map(\.id))),
              let canUndo = response["undo_available"] as? Bool, !canUndo || !ids.isEmpty else { return nil }
        let count = ids.count
        let amount = count == preview.count ? "Atlas recovered the confirmation for all \(count) changes."
            : "Atlas confirmed \(count) of \(preview.count) changes. Check the records before trying again."
        return (amount + (canUndo ? " You can undo the confirmed changes." : ""), canUndo ? preview.previewID : nil)
    }

    /// The one sentence for a finished bulk change; `failedIDs` are the records that were not changed, so the screen can mark them.
    public static func summary(_ response: [String: Any], domain: OwnDomain) -> (text: String, failedIDs: [String], bulkID: String?) {
        let status = response["status"] as? String ?? ""
        let items = response["items"] as? [[String: Any]] ?? []
        let failed = items.filter { ($0["status"] as? String) != "done" }.compactMap { $0["id"] as? String }
        let done = response["done"] as? Int ?? 0
        let bulkID = response["bulk_id"] as? String
        switch status {
        case "done": return ("Done: \(done) \(noun(count: done, domain: domain)) changed. You can undo this.", [], bulkID)
        case "partial":
            return ("\(done) of \(items.count) \(noun(count: items.count, domain: domain)) changed. \(failed.count) could not be changed and are as they were. You can undo the rest.", failed, bulkID)
        case "failed": return ("None of these could be changed. Everything is as it was.", failed, nil)
        default: return (refusals[response["code"] as? String ?? ""] ?? "Atlas could not make this change. Nothing was changed.", [], nil)
        }
    }

    public static func undoSummary(_ response: [String: Any], domain: OwnDomain) -> String {
        let items = response["items"] as? [[String: Any]] ?? []
        let back = items.filter { ($0["status"] as? String) != "failed" }.count
        let failed = items.count - back
        switch response["status"] as? String ?? "" {
        case "done": return "Undone: \(back) \(noun(count: back, domain: domain)) are back as they were."
        case "partial": return "\(back) are back as they were. \(failed) changed again since, so Atlas left them as they are now."
        case "failed": return "Nothing could be undone: these changed again since, so Atlas left them as they are now."
        default: return refusals[response["code"] as? String ?? ""] ?? "Atlas could not undo this."
        }
    }
}
