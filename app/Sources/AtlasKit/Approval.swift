import CoreFoundation
import Foundation

/// What the owner sees when an action needs approval (UI/UX specification 4.8; PRD 4.4). It shows the exact action and payload in plain words. A material change to the payload invalidates the
/// approval, nothing is approved without a deliberate tap, and an action Atlas cannot describe is never presented for approval.
public struct ApprovalRow: Equatable { public let label: String; public let value: String }

public enum ApprovalState: Equatable {
    case pending, invalidated, approved, declining, declined, expired, completed, failed(String)
}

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
    ]

    public static func standardTitle(_ action: String) -> String? { titles[action] }

    private static let consequences: [Int: String] = [
        1: "This sends information outside your Mac.",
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

    /// Nil when the action or category is not one Atlas can describe in plain words: such an action is never shown for approval.
    /// `title` is the plain-words name the Core's connector catalogue gives a connector action (`ConnectorView.Change.title`); a built-in action uses its own.
    public static func describe(approvalID: String, action: String, payload: [String: Any], category: Int, title catalogueTitle: String? = nil) -> ApprovalSummary? {
        guard let title = titles[action] ?? catalogueTitle.flatMap({ $0.isEmpty ? nil : $0 }),
              let consequence = consequences[category],
              let fingerprint = payloadFingerprint(payload) else { return nil }
        let rows = payload.sorted { $0.key < $1.key }.flatMap { field -> [ApprovalRow] in
            if ["travel.book", "shopping.purchase"].contains(action), ["total_minor", "refund_fee_minor", "cancel_fee_minor"].contains(field.key) {
                let scope = action == "travel.book" ? "Whole-party" : "Whole-order"
                let label = scope + (field.key == "total_minor" ? " total" : " cancellation fee")
                if let currency = payload["currency"] as? String, let amount = field.value as? Int64 {
                    return [ApprovalRow(label: label, value: TravelBookingPreview.displayAmount(amount, currency: currency))]
                }
                return fields(field.value, label: label)
            }
            return fields(field.value, label: humanise(field.key))
        }
        return ApprovalSummary(approvalID: approvalID, action: action, title: title, rows: rows, consequence: consequence, category: category, fingerprint: fingerprint)
    }

    static func payloadFingerprint(_ payload: [String: Any]) -> String? {
        guard JSONSerialization.isValidJSONObject(payload),
              let encoded = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]) else { return nil }
        return String(decoding: encoded, as: UTF8.self)
    }
}

public struct ApprovalFlow: Equatable {
    public private(set) var summary: ApprovalSummary
    public private(set) var state: ApprovalState = .pending
    public private(set) var completionDetail: String?
    public private(set) var receiptReference: String?
    public let expiresAt: Date

    public init(summary: ApprovalSummary, expiresAt: Date) { self.summary = summary; self.expiresAt = expiresAt }

    /// The owner can approve only while the approval is pending and has not run out.
    public func canApprove(now: Date) -> Bool { state == .pending && now < expiresAt }

    public mutating func expireIfDue(now: Date) { if state == .pending && now >= expiresAt { state = .expired } }

    /// If the payload shown is no longer the exact payload, the approval is invalid and a new one must be asked for.
    public mutating func payloadChanged(to payload: [String: Any]) {
        guard state == .pending || state == .approved else { return }
        if ApprovalDescriber.payloadFingerprint(payload) != summary.fingerprint {
            state = .invalidated
        }
    }

    public mutating func approved(now: Date) -> Bool {
        guard canApprove(now: now) else { return false }
        state = .approved
        return true
    }

    public mutating func beginDeclining() -> Bool {
        guard state == .pending else { return false }
        state = .declining
        return true
    }

    public mutating func declineFinished(confirmed: Bool) {
        guard state == .declining else { return }
        state = confirmed ? .declined : .failed("Atlas couldn’t confirm the decline. Check Activity before trying again.")
    }
    mutating func recordAttempt(reference: String) {
        guard state == .approved else { return }
        receiptReference = reference
    }
    public mutating func finished(success: Bool, message: String) {
        guard state == .approved else { return }
        completionDetail = success && !message.isEmpty ? message : nil
        state = success ? .completed : .failed(message)
    }
}
