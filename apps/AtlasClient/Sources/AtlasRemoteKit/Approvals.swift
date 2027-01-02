import CoreFoundation
import CryptoKit
import Foundation

/// An approval the owner has given whose execution is not yet confirmed. Kept on disk until the Core answers.
public struct ApprovedAction: Codable, Equatable, Sendable {
    public let approvalID: String
    public let action: String
    public let payload: Data
    public init(approvalID: String, action: String, payload: Data) { self.approvalID = approvalID; self.action = action; self.payload = payload }
    public var idempotencyKey: String {
        SHA256.hash(data: Data(("atlas-approved-action:" + approvalID).utf8)).map { String(format: "%02x", $0) }.joined()
    }
}

/// What the owner sees when an action needs approval (UI/UX specification 4.8; PRD 4.4). It shows the exact action and payload in plain words. A material change to the payload invalidates the
/// approval, nothing is approved without a deliberate tap, and an action Atlas cannot describe is never presented for approval.
public struct ApprovalRow: Equatable { public let label: String; public let value: String }

public struct ApprovalSummary: Equatable {
    public let approvalID: String
    public let action: String
    public let title: String
    public let rows: [ApprovalRow]
    public let consequence: String
    public let category: Int
    /// A stable text of the exact payload, used only to detect that it changed.
    let fingerprint: String
}

public enum ApprovalDescriber {
    private static let titles: [String: String] = [
        "calendar.send_invitation": "Send a calendar invitation",
        "travel.book": "Book this exact travel quote",
        "shopping.purchase": "Buy this exact order",
        "notes.erase": "Permanently erase a note",
        "calendar.erase": "Permanently erase a calendar event",
        "contacts.erase": "Permanently erase a contact",
        "conversation.erase": "Permanently delete a conversation",
    ]

    public static func standardTitle(_ action: String) -> String? { titles[action] }

    private static let consequences: [Int: String] = [
        1: "This sends information outside your Atlas.",
        2: "This spends money.",
        3: "This cannot be undone.",
        4: "This changes physical access or a safety system.",
    ]

    static func humanise(_ key: String) -> String {
        let spaced = key.replacingOccurrences(of: "_", with: " ")
        return spaced.prefix(1).uppercased() + spaced.dropFirst()
    }

    static func render(_ value: Any) -> String {
        if let text = value as? String { return text }
        if let number = value as? NSNumber {
            if CFGetTypeID(number) == CFBooleanGetTypeID() { return number.boolValue ? "Yes" : "No" }
            return number.stringValue
        }
        if value is NSNull { return "None" }
        if JSONSerialization.isValidJSONObject(value), let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]), let text = String(data: data, encoding: .utf8) { return text }
        return "\(value)"
    }

    private static func fields(_ value: Any, label: String, depth: Int = 0) -> [ApprovalRow] {
        if depth < 4, let object = value as? [String: Any], !object.isEmpty {
            return object.sorted { $0.key < $1.key }.flatMap { field in
                fields(field.value, label: label + " → " + humanise(field.key), depth: depth + 1)
            }
        }
        if depth < 4, let list = value as? [Any], !list.isEmpty {
            return list.enumerated().flatMap { item in
                fields(item.element, label: label + " " + String(item.offset + 1), depth: depth + 1)
            }
        }
        return [ApprovalRow(label: label, value: render(value))]
    }

    /// Nil when the action or category is not one this client can describe in plain words: such an action is never offered for approval here.
    public static func describe(approvalID: String, action: String, payload: [String: Any], category: Int) -> ApprovalSummary? {
        guard let title = titles[action],
              let consequence = consequences[category],
              let fingerprint = payloadFingerprint(payload) else { return nil }
        let rows = payload.sorted { $0.key < $1.key }.flatMap { field -> [ApprovalRow] in
            fields(field.value, label: humanise(field.key))
        }
        return ApprovalSummary(approvalID: approvalID, action: action, title: title, rows: rows, consequence: consequence, category: category, fingerprint: fingerprint)
    }

    static func payloadFingerprint(_ payload: [String: Any]) -> String? {
        guard JSONSerialization.isValidJSONObject(payload),
              let encoded = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]) else { return nil }
        return String(decoding: encoded, as: UTF8.self)
    }
}

