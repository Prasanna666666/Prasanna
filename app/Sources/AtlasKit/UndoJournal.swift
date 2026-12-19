import Foundation

public struct UndoJournalEntry: Equatable, Identifiable, Sendable {
    public let id: String
    public let actionID: String?
    public let domain: OwnDomain?
    public let externalUndo: Bool
    public let name: String
    public let timestamp: Date?
    public let detail: String
    public let receiptReference: String
    public let approvalReference: String?
    public let needsOutcomeCheck: Bool
    private let eligible: Bool

    public var undoActionID: String? { eligible && (domain != nil || externalUndo) ? actionID : nil }

    public static func decode(_ response: [String: Any]) throws -> [Self] {
        guard let rows = response["receipts"] as? [[String: Any]], rows.count <= 200 else {
            throw AtlasError.core(code: "internal_error")
        }
        let entries = rows.compactMap(make)
        guard entries.count == rows.count, Set(entries.map(\.id)).count == entries.count else { throw AtlasError.core(code: "internal_error") }
        return entries
    }

    private static func make(_ row: [String: Any]) -> Self? {
        guard let action = row["action"] as? String, let receiptKey = row["idempotency_key"] as? String,
              let status = row["status"] as? String, ["done", "outcome_unknown"].contains(status),
              let undo = row["undo"] as? String, ["available", "undone", "undo_outcome_unknown", "not_reversible", "unavailable"].contains(undo),
              let reference = reference(for: receiptKey) else { return nil }
        let parts = action.split(separator: ".", maxSplits: 1)
        let verb = parts.count == 2 ? String(parts[1]) : ""
        let labels = ["create": "Added", "edit": "Edited", "archive": "Removed"]
        let domain = labels[verb] == nil ? nil : parts.first.flatMap { OwnDomain(rawValue: String($0)) }
        let remoteReversible = ["home.control_device": "Home device adjustment", "work.update_task": "Work task update"]
        let otherActions = ["travel.book": "Travel booking", "calendar.send_invitation": "Calendar invitation",
                            "home.unlock_door": "Door or alarm change", "shopping.purchase": "Purchase",
                            "messaging.send_message": "Sent message", "cloud_storage.upload": "Shared file"]
        let external = remoteReversible[action] != nil
        let name = domain.map { (labels[verb] ?? "Changed") + " · " + $0.title }
            ?? remoteReversible[action] ?? otherActions[action] ?? "Another Atlas action"
        let actionID = (row["action_id"] as? String).flatMap {
            $0.range(of: #"^[a-f0-9]{16}$"#, options: .regularExpression) == nil ? nil : $0
        }
        var approvalReference: String?
        if let raw = row["approval"] {
            guard let approval = raw as? [String: Any], let id = approval["reference"] as? String,
                  id.range(of: #"^[a-f0-9]{16}$"#, options: .regularExpression) != nil,
                  let category = approval["category"] as? Int, (1...4).contains(category) else { return nil }
            approvalReference = String(id.prefix(12))
        }
        let needsCheck = status == "outcome_unknown" || (status == "done" && undo == "undo_outcome_unknown")
        let detail: String
        switch (status, undo) {
        case ("outcome_unknown", _): detail = "Atlas couldn’t confirm what happened. Check the original service before trying again."
        case ("done", "undone"): detail = "Undone."
        case ("done", "available") where domain != nil: detail = "Can be undone now."
        case ("done", "available") where external: detail = "Can ask the same connected service to restore the previous state."
        case ("done", "not_reversible"): detail = "This action can’t be undone in Atlas. Check the original service if you need to change it."
        case ("done", "unavailable") where external: detail = "Undo is unavailable for this connection. Atlas never sends a reversal to a different connection."
        case ("done", "undo_outcome_unknown"): detail = "Atlas couldn’t confirm the previous undo. Don’t repeat it."
        case ("done", _): detail = "Done. No undo is available here."
        default: return nil
        }
        return Self(id: action + ":" + receiptKey, actionID: actionID, domain: domain, externalUndo: external, name: name,
                    timestamp: SourceAccessHistory.date(row["at"]), detail: detail, receiptReference: reference, approvalReference: approvalReference, needsOutcomeCheck: needsCheck,
                    eligible: status == "done" && undo == "available")
    }

    private static func reference(for key: String) -> String? {
        if key.range(of: #"\A[A-Za-z0-9_:-]{1,256}\z"#, options: .regularExpression) != nil {
            return String(key.prefix(12))
        }
        guard key.range(of: #"\A@workflow:[a-f0-9]{64}:(?:[0-9]|1[0-5])\z"#, options: .regularExpression) != nil else { return nil }
        let parts = key.split(separator: ":")
        guard parts.count == 3, let step = Int(parts[2]) else { return nil }
        return String(parts[1].prefix(8)) + " · step " + String(step + 1)
    }

}


public struct UndoJournalPage: Sendable {
    public let rows: [UndoJournalEntry]
    public let total: Int
    public let offset: Int
    public let next: String?
    public let previous: String?
    private static let size = 100
    private static let cursorPattern = #"\A(0|[1-9][0-9]{0,8}):[a-f0-9]{20}\z"#

    public static func acceptsCursor(_ value: String) -> Bool {
        value.range(of: cursorPattern, options: .regularExpression) != nil
    }

    public static func decode(_ raw: [String: Any], requested: String?) throws -> Self {
        let rows = try UndoJournalEntry.decode(raw)
        let parts = requested?.split(separator: ":")
        let requestedOffset = parts?.first.flatMap { Int(String($0)) } ?? 0
        guard requested.map(acceptsCursor) ?? true,
              let count = raw["total"] as? Int, (0...999_999_999).contains(count),
              let offset = raw["offset"] as? Int, offset >= 0, offset == requestedOffset, offset.isMultiple(of: size),
              (offset == 0 || offset < count), rows.count == min(size, count - offset),
              cursor(raw["next"], expected: offset + size < count ? offset + size : nil, fingerprint: parts?.last),
              cursor(raw["previous"], expected: offset > 0 ? offset - size : nil, fingerprint: parts?.last)
        else { throw AtlasError.core(code: "internal_error") }
        return Self(rows: rows, total: count, offset: offset, next: raw["next"] as? String, previous: raw["previous"] as? String)
    }

    private static func cursor(_ wire: Any?, expected: Int?, fingerprint: Substring?) -> Bool {
        guard let expected else { return wire is NSNull }
        guard let value = wire as? String, acceptsCursor(value) else { return false }
        let parts = value.split(separator: ":")
        return parts.first == Substring(String(expected)) && (fingerprint == nil || parts.last == fingerprint)
    }
}
