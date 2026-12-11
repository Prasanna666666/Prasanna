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
        return .loaded(BackupView(destinationLine: destinationLine, scheduleLine: scheduleLine, keepLine: keepLine, lastLine: lastLine, destinationReady: state == "ready", dailyHour: hour, keep: keep))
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
        destinationState(code.hasPrefix("destination_") ? String(code.dropFirst("destination_".count)) : code) + " Nothing was changed."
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
        case "weak_passphrase", "bad_passphrase": return "The last backup could not use your recovery passphrase."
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
