import Foundation

/// Only opaque references and action kinds are in this list. Exact payloads are read separately on Review.
public struct PendingApprovalPage: Sendable {
    public struct Entry: Identifiable, Sendable {
        public let id: String
        public let action: String
        public let expiresAt: Date
        public var title: String {
            ApprovalDescriber.standardTitle(action) ?? action.split(separator: ".").map {
                ApprovalDescriber.humanise(String($0))
            }.joined(separator: ": ")
        }
    }

    public let items: [Entry]
    public let truncated: Bool

    public init(_ value: [String: Any]) throws {
        guard let rows = value["items"] as? [[String: Any]], rows.count <= 30, let truncated = value["truncated"] as? Bool,
              !truncated || rows.count == 30 else { throw AtlasError.core(code: "internal_error") }
        let clock = ISO8601DateFormatter()
        clock.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let result = try rows.map { row -> Entry in
            guard let id = row["approval_id"] as? String, id.range(of: "^[0-9a-f]{16}$", options: .regularExpression) != nil,
                  let action = row["action"] as? String,
                  action.range(of: #"^[a-z][a-z_]{1,30}\.[a-z][a-z_]{1,30}$"#, options: .regularExpression) != nil,
                  let date = row["expires_at"] as? String, let expiry = clock.date(from: date) else { throw AtlasError.core(code: "internal_error") }
            return Entry(id: id, action: action, expiresAt: expiry)
        }
        guard Set(result.map(\.id)).count == result.count else { throw AtlasError.core(code: "internal_error") }
        self.items = result
        self.truncated = truncated
    }
}

public struct ApprovalHistoryPage: Sendable {
    public struct Row: Identifiable, Sendable {
        public let id: String
        public let title: String
        public let status: String
        public let requestedAt: Date
    }

    public let items: [Row]
    public let truncated: Bool

    public init(_ value: [String: Any]) throws {
        guard let rows = value["items"] as? [[String: Any]], rows.count <= 50, let truncated = value["truncated"] as? Bool,
              !truncated || rows.count == 50 else { throw AtlasError.core(code: "internal_error") }
        let clock = ISO8601DateFormatter()
        let status = [
            "used": "Approval used. See Action receipts for the outcome.",
            "withdrawn": "Declined or withdrawn",
            "expired": "Expired",
            "approved_not_used": "Approved but not used",
            "awaiting_review": "Awaiting review",
        ]
        let decoded = try rows.map { row -> Row in
            guard let id = row["approval_id"] as? String, id.range(of: "^[0-9a-f]{16}$", options: .regularExpression) != nil,
                  let action = row["action"] as? String, let state = row["state"] as? String, let words = status[state],
                  let at = row["requested_at"] as? String else { throw AtlasError.core(code: "internal_error") }
            clock.formatOptions = [.withInternetDateTime]
            var date = clock.date(from: at)
            if date == nil {
                clock.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
                date = clock.date(from: at)
            }
            guard let date else { throw AtlasError.core(code: "internal_error") }
            let title = ApprovalDescriber.standardTitle(action) ?? action.split(separator: ".").map {
                ApprovalDescriber.humanise(String($0))
            }.joined(separator: ": ")
            return Row(id: id, title: title, status: words, requestedAt: date)
        }
        guard Set(decoded.map(\.id)).count == decoded.count else { throw AtlasError.core(code: "internal_error") }
        self.items = decoded
        self.truncated = truncated
    }
}
