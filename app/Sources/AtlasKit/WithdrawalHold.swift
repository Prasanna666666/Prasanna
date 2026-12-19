import Foundation

/// Opaque grant IDs only. This Mac hides them until the Core confirms withdrawal.
public enum WithdrawalHold {
    public static func ids(_ values: [String]) -> Set<String> {
        Set(values.filter { $0.range(of: #"\Ag[0-9a-f]{24}\z"#, options: .regularExpression) != nil })
    }

    public static func active(in consentRows: [[String: Any]]) -> Set<String>? {
        var active = Set<String>()
        var seen = Set<String>()
        for row in consentRows {
            guard let id = row["grant_id"] as? String, ids([id]).contains(id), seen.insert(id).inserted,
                  let revoked = row["revoked"] as? Bool else { return nil }
            if !revoked { active.insert(id) }
        }
        return active
    }
}
