import XCTest
@testable import AtlasKit

final class BackupTests: XCTestCase {
    private func status(_ extra: [String: Any] = [:]) -> [String: Any] {
        var value: [String: Any] = ["destination": "/Volumes/Spare/Atlas Backups", "destination_state": "ready", "daily_hour": 3, "keep": 7, "verified_backups": 2,
                                    "latest_verified_at": "2026-11-23T03:00:00+00:00", "last_outcome": "backed_up", "last_outcome_at": "2026-11-23T03:00:00+00:00"]
        for (key, item) in extra { value[key] = item }
        return value
    }

    func testTheDestinationScheduleRetentionAndLastOutcomeAreShownInPlainWords() {
        guard case .loaded(let view) = BackupOutcome.status(status()) else { return XCTFail() }
        XCTAssertEqual(view.destinationLine, "Backups go to the folder \u{201C}Atlas Backups\u{201D}. The folder is ready.")
        XCTAssertEqual(view.scheduleLine, "A backup is made every day after 03:00.")
        XCTAssertEqual(view.keepLine, "Atlas keeps the newest 7 backups that check out, and has 2 now. A backup that does not check out is never deleted.")
        XCTAssertEqual(view.lastLine, "The last backup was made and checked.")
        XCTAssertTrue(view.destinationReady)
        XCTAssertEqual(view.dailyHour, 3)
        XCTAssertEqual(view.keep, 7)
    }

    func testNoFolderNoScheduleAndAMissingDiskAreExplained() {
        guard case .loaded(let unset) = BackupOutcome.status(status(["destination": NSNull(), "destination_state": "not_set", "daily_hour": NSNull(), "last_outcome": NSNull()])) else { return XCTFail() }
        XCTAssertTrue(unset.destinationLine.hasPrefix("Choose a folder"))
        XCTAssertEqual(unset.scheduleLine, "Backups are made only when you ask.")
        XCTAssertEqual(unset.lastLine, "No backup has been made yet.")
        XCTAssertFalse(unset.destinationReady)
        guard case .loaded(let missing) = BackupOutcome.status(status(["destination_state": "missing", "last_outcome": "destination_missing"])) else { return XCTFail() }
        XCTAssertTrue(missing.destinationLine.contains("cannot be found"))
        XCTAssertEqual(missing.lastLine, "The last backup was skipped because the folder could not be found.")
        guard case .unavailable(.unknownState) = BackupOutcome.status([:]) else { return XCTFail() }  // a response without the facts fails safe
    }

    func testEveryCodeIsTurnedIntoWordsAndARefusedFolderSaysNothingChanged() {
        let outcomes = ["backed_up", "verified", "no_backup_yet", "could_not_complete", "verification_failed", "destination_not_set", "destination_missing", "destination_not_writable",
                        "destination_not_a_folder", "destination_not_absolute", "destination_inside_data_folder", "weak_passphrase", "nothing_to_back_up", "not_enough_space", "backup_exists",
                        "missing_db_key", "bad_manifest", "missing_file", "size_mismatch", "hash_mismatch", "bad_passphrase", "manifest_not_authentic", "db_unreadable", "integrity_failed",
                        "count_mismatch", "something_new"]
        for code in outcomes {
            let text = BackupOutcome.outcome(code)
            XCTAssertFalse(text.isEmpty)
            XCTAssertFalse(text.contains("_"), "\(code) must not leak a code to the screen")
        }
        for code in ["destination_not_absolute", "destination_missing", "destination_not_a_folder", "destination_not_writable", "destination_inside_data_folder"] {
            let text = BackupOutcome.refusal(code)
            XCTAssertTrue(text.hasSuffix("Nothing was changed."), code)
            XCTAssertFalse(text.contains("_"), code)
        }
        XCTAssertEqual(BackupOutcome.settingsMessage(status(["refused": "destination_inside_data_folder"])),
                       "That folder is inside Atlas's own data folder, so a backup there would be lost with it. Choose another one. Nothing was changed.")
        XCTAssertNil(BackupOutcome.settingsMessage(status()))
        XCTAssertEqual(BackupOutcome.clock(0), "00:00")
        XCTAssertEqual(BackupOutcome.clock(23), "23:00")
    }

    func testTheNewUpdateRefusalsAreExplained() {
        XCTAssertTrue(UpdateOutcome.refusal("backup_failed").contains("backup"))
        XCTAssertTrue(UpdateOutcome.refusal("backup_not_set_up").contains("backup"))
        XCTAssertTrue(UpdateOutcome.refusal("schema_newer_than_target").contains("newer"))
        XCTAssertTrue(UpdateOutcome.refusal("schema_unknown").contains("cannot be sure"))
        for code in ["backup_failed", "backup_not_set_up", "schema_newer_than_target", "schema_unknown"] { XCTAssertFalse(UpdateOutcome.refusal(code).contains("_")) }
    }
}
