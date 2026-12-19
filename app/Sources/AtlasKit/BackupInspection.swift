import Foundation

/// Deliberately separate file integrity from an authenticated key/data check and from restore.
public enum BackupInspection: Equatable, Sendable {
    case integrityOnly, authenticated, authenticatedWithMemory, rehearsed, refused, unavailable
    case authenticatedWithAccessHistory(count: Int, savedMemory: Bool)

    public static func acceptsPhrase(_ phrase: String) -> Bool {
        phrase.utf8.count <= 512 && !phrase.contains { $0.isNewline || $0 == "\0" }
    }

    public static func parse(status: Int32, output: String, usedPhrase: Bool, rehearse: Bool = false) -> Self {
        let line = output.trimmingCharacters(in: .newlines)
        if rehearse {
            if status == 0, line == "rehearse: ok", usedPhrase { return .rehearsed }
            return status == 1 && line.hasPrefix("rehearse: refused ") ? .refused : .unavailable
        }
        if status == 0, line == "verify: ok", !usedPhrase { return .integrityOnly }
        if status == 0, line == "verify: ok authenticated", usedPhrase { return .authenticated }
        if status == 0, line == "verify: ok authenticated with saved memory", usedPhrase { return .authenticatedWithMemory }
        if status == 0, usedPhrase {
            for (prefix, memory) in [("verify: ok authenticated previous_access=", false),
                                     ("verify: ok authenticated with saved memory previous_access=", true)] where line.hasPrefix(prefix) {
                let digits = String(line.dropFirst(prefix.count))
                if let count = Int(digits), (1...64).contains(count), digits == String(count) {
                    return .authenticatedWithAccessHistory(count: count, savedMemory: memory)
                }
            }
        }
        return status == 1 && line.hasPrefix("verify: refused") ? .refused : .unavailable
    }

    public var message: String {
        switch self {
        case .integrityOnly: return "File sizes and hashes matched. The recovery phrase and encrypted data were not checked."
        case .authenticated: return "The recovery phrase authenticated this backup. The encrypted databases opened and matched the saved counts. Nothing was restored."
        case .authenticatedWithMemory: return "The recovery phrase authenticated this backup, including the encrypted saved-memory database. Its integrity and saved counts checked out. Nothing was restored."
        case .authenticatedWithAccessHistory(let count, let savedMemory):
            let audit = count == 1 ? "one earlier access journal" : "\(count) earlier access journals"
            let memory = savedMemory ? " It also includes saved memory." : ""
            return "The recovery phrase authenticated this backup, including \(audit).\(memory) Old permissions cannot be reactivated from these journals. Nothing was restored."
        case .rehearsed: return "Atlas restored and checked a temporary copy, then removed it. Your live data, permissions, and Keychain were not changed."
        case .refused: return "This backup could not be verified. Check the selected folder and recovery phrase; do not rely on this copy yet."
        case .unavailable: return "Atlas couldn’t run the backup check. Nothing was restored."
        }
    }
}

public enum ReplacementRestoreOutcome: Equatable, Sendable {
    case restored, refused, notAvailable, interrupted, unconfirmed

    public var needsRecoveryReview: Bool { self == .interrupted || self == .unconfirmed }

    public static func parse(status: Int32, output: String) -> Self {
        let line = output.trimmingCharacters(in: .newlines)
        if status == 0, line.range(
            of: #"\Arestore-replacement: ok [1-9][0-9]* files, grants not restored, re-enrol on this Mac\z"#,
            options: .regularExpression
        ) != nil { return .restored }
        if status == 1, line.range(
            of: #"\Arestore-replacement: refused (bad_passphrase|recovery_phrase_required|bad_manifest|target_not_empty|target_in_use|hash_mismatch|size_mismatch|count_mismatch|action_state_mismatch)\z"#,
            options: .regularExpression
        ) != nil { return .refused }
        if status == 1, line.range(
            of: #"\Arestore-replacement: refused (commit_incomplete|commit_unconfirmed|journal_unreadable|key_proof_mismatch|promoted_missing|restore_target_changed|staged_missing)\z"#,
            options: .regularExpression
        ) != nil { return .interrupted }
        return .unconfirmed
    }

    public var message: String {
        switch self {
        case .restored: return "Backup restored. Atlas will set up this Mac locally. Reconnect any sources or devices you want to use."
        case .refused: return "Restore declined. Check that the selected backup is intact, the recovery phrase is correct, and Atlas is not already set up here."
        case .notAvailable: return "Atlas can only restore this way on a fresh Mac profile without existing Atlas data or an owner key."
        case .interrupted: return "Atlas stopped because it couldn’t verify the restore folder or its encryption keys. Keep the backup and the existing folder. Don’t restart the restore into another folder."
        case .unconfirmed: return "Atlas couldn’t confirm the restore. Quit and reopen Atlas before attempting another restore."
        }
    }
}
