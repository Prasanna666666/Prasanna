import Foundation

/// Backups in Settings (UC-L15): the folder the owner chose, the daily time, how many verified backups are kept, and what happened last, all in plain words. Every code from the Core is turned
/// into a sentence here; a code never reaches the screen.
public struct BackupView: Equatable {
    public let destinationLine: String
    public let scheduleLine: String
    public let keepLine: String
    public let lastLine: String
    public let destinationReady: Bool
    public let dailyHour: Int?
    public let keep: Int
    public let coverage: [BackupCoverage]
    public let includeMemory: Bool
    public let canIncludeMemory: Bool
    public let memoryDestinationStamp: String?
}

public struct BackupCoverage: Equatable, Identifiable {
    public let id: String
    public let area: String
    public let behavior: String
}

public enum BackupOutcome {
    public static func status(_ response: [String: Any]) -> LoadState<BackupView> {
        guard let state = response["destination_state"] as? String, let keep = response["keep"] as? Int, let verified = response["verified_backups"] as? Int else {
            return .unavailable(.unknownState)
        }
        let destination = response["destination"] as? String
        let hour = response["daily_hour"] as? Int
        let folderName = destination.map { URL(fileURLWithPath: $0).lastPathComponent }
        let destinationLine = folderName.map { "Backups go to the folder \u{201C}\($0)\u{201D}. \(destinationState(state))" } ?? destinationState(state)
        let scheduleLine = hour.map { "A backup is made every day after \(clock($0))." } ?? "Backups are made only when you ask."
        let keepLine = "Atlas keeps the newest \(keep) backup\(keep == 1 ? "" : "s") that check out, and has \(verified) now. A backup that does not check out is never deleted."
        let lastLine = (response["last_outcome"] as? String).map(outcome) ?? "No backup has been made yet."
        return .loaded(BackupView(destinationLine: destinationLine, scheduleLine: scheduleLine, keepLine: keepLine, lastLine: lastLine,
                                  destinationReady: state == "ready", dailyHour: hour, keep: keep, coverage: coverage(response["storage_inventory"]),
                                  includeMemory: response["include_memory"] as? Bool == true,
                                  canIncludeMemory: response["can_include_memory"] as? Bool == true,
                                  memoryDestinationStamp: response["memory_destination_stamp"] as? String))
    }

    private static func coverage(_ raw: Any?) -> [BackupCoverage] {
        let names = [
            "conversation_history": "Question history", "owner_records": "Local records and edits", "access_history": "Past access decisions",
            "finance_records": "Finance records", "health_records": "Health records", "public_identity_and_action_journals": "Public IDs and action history",
            "governed_memory": "Saved memory", "source_indexes": "Search indexes", "models": "Offline model files", "original_sources": "Original files and mail",
            "pairing_and_connector_secrets": "Phone pairing and connection credentials"
        ]
        let modes = ["restored_encrypted": "Encrypted; restored when present", "audit_only": "History only; no permissions restored", "not_copied": "Not backed up"]
        var seen = Set<String>()
        return (raw as? [[String: String]] ?? []).compactMap { row in
            guard let key = row["area"], let title = names[key], let mode = row["mode"], let label = modes[mode], seen.insert(key).inserted else { return nil }
            return BackupCoverage(id: key, area: title, behavior: label)
        }
    }

    /// The hour in a plain 24-hour form, e.g. "03:00".
    public static func clock(_ hour: Int) -> String { String(format: "%02d:00", max(0, min(23, hour))) }

    public static func destinationState(_ code: String) -> String {
        switch code {
        case "ready": return "The folder is ready."
        case "not_set": return "Choose a folder for your backups. It must not be inside Atlas's own data folder."
        case "missing": return "That folder cannot be found right now (is the disk plugged in?). Backups wait until it is back."
        case "not_a_folder", "not_absolute": return "That is not a folder Atlas can use. Choose another one."
        case "not_writable": return "Atlas cannot write to that folder. Choose another one."
        case "inside_data_folder": return "That folder is inside Atlas's own data folder, so a backup there would be lost with it. Choose another one."
        default: return "Atlas cannot say whether that folder can be used."
        }
    }

    /// Why a chosen folder was refused; nothing was changed.
    public static func refusal(_ code: String) -> String {
        if code == "backup_destination_changed" { return "The backup folder changed. Review it again before including saved memory." }
        if code == "memory_not_available" { return "Saved memory is unavailable on this installation. Nothing was changed." }
        if code == "backup_authority_ended" { return "Atlas can no longer confirm this owner session. Nothing was changed." }
        return destinationState(code.hasPrefix("destination_") ? String(code.dropFirst("destination_".count)) : code) + " Nothing was changed."
    }

    /// What happened last, in plain words.
    public static func outcome(_ code: String) -> String {
        switch code {
        case "backed_up": return "The last backup was made and checked."
        case "verified": return "The newest backup was checked and is complete."
        case "no_backup_yet": return "There is no backup in that folder yet."
        case "destination_missing": return "The last backup was skipped because the folder could not be found."
        case "destination_not_set": return "No backup was made because no folder is chosen."
        case "destination_not_writable", "destination_not_a_folder", "destination_not_absolute", "destination_inside_data_folder": return "No backup was made because the folder cannot be used."
        case "not_enough_space": return "The last backup was not made because the folder's disk is too full."
        case "backup_destination_changed": return "Your backup folder changed. Atlas did not copy your saved memory. Review the folder and enable it again."
        case "memory_not_available": return "This backup could not include saved memory, so Atlas did not create an incomplete backup."
        case "access_history_unavailable": return "Atlas couldn’t preserve earlier access history. It kept the existing backups and did not create an incomplete one."
        case "recovery_phrase_not_set": return "No backup was made. Set your recovery phrase in Keychain using the Atlas backup setup command."
        case "weak_passphrase", "bad_passphrase": return "The last backup could not use your recovery passphrase."
        case "action_state_mismatch":
            return "The backup contains mismatched action history. Atlas did not restore it."
        case "missing_file", "size_mismatch", "hash_mismatch", "bad_manifest", "manifest_not_authentic", "db_unreadable", "integrity_failed", "count_mismatch", "verification_failed":
            return "The newest backup did not check out. It was kept, and the next backup will be a fresh one."
        default: return "The last backup could not be completed."
        }
    }

    /// What the owner is told after changing the settings: the refusal, or nothing.
    public static func settingsMessage(_ response: [String: Any]) -> String? {
        (response["refused"] as? String).map(refusal)
    }
}
