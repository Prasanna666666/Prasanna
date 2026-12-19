import Foundation

public enum AppleAccountContext {
    /// A missing current fingerprint means the system identity could not be compared, not that the account is unchanged.
    public static func requiresReview(previous: Data?, current: Data?, existingSetup: Bool) -> Bool {
        guard let current else { return true }
        guard let previous else { return existingSetup }
        return previous != current
    }
}
