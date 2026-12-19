import Foundation

/// A signed owner-only inventory row. An invalid timestamp must not be interpreted as active access.
public struct PairedDeviceAccess: Identifiable, Equatable, Sendable {
    public let id: String
    public let label: String
    public let pairedAt: Date
    public let revokedAt: Date?
    public let revoked: Bool

    public static func decode(_ rows: [[String: Any]]) throws -> [Self] {
        var ids: Set<String> = []
        return try rows.map { row in
            guard let id = row["device_id"] as? String,
                  id.range(of: "^[A-Za-z0-9_-]{8,64}$", options: .regularExpression) != nil, ids.insert(id).inserted,
                  let label = row["label"] as? String, let paired = SourceAccessHistory.date(row["paired_at"]),
                  let revoked = row["revoked_at"] else { throw AtlasError.core(code: "internal_error") }
            let at = SourceAccessHistory.date(revoked)
            guard revoked is NSNull || at != nil else { throw AtlasError.core(code: "internal_error") }
            let hasRevocation = row["revoked"] as? Bool
            guard row["revoked"] == nil || hasRevocation != nil, hasRevocation != false || at == nil else {
                throw AtlasError.core(code: "internal_error")
            }
            return Self(id: id, label: label.isEmpty ? "Unnamed device" : label, pairedAt: paired, revokedAt: at,
                        revoked: hasRevocation ?? (at != nil))
        }
    }
}
