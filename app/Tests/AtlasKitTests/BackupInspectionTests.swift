import XCTest
@testable import AtlasKit

final class BackupInspectionTests: XCTestCase {
    func testRehearsalNeverTreatsVerificationAsRestore() {
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "rehearse: ok", usedPhrase: true, rehearse: true), .rehearsed)
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "verify: ok authenticated", usedPhrase: true, rehearse: true), .unavailable)
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "rehearse: ok", usedPhrase: false, rehearse: true), .unavailable)
    }

    func testIntegrityAndAuthenticatedReadbackCannotBeConfused() {
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "verify: ok\n", usedPhrase: false), .integrityOnly)
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "verify: ok authenticated\n", usedPhrase: true), .authenticated)
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "verify: ok authenticated with saved memory\n", usedPhrase: true), .authenticatedWithMemory)
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "verify: ok authenticated with saved memory\n", usedPhrase: false), .unavailable)
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "verify: ok\n", usedPhrase: true), .unavailable)
        XCTAssertEqual(BackupInspection.parse(status: 1, output: "verify: refused bad_passphrase\n", usedPhrase: true), .refused)
        XCTAssertEqual(BackupInspection.parse(status: 1, output: "verify: ok authenticated\n", usedPhrase: true), .unavailable)
    }

    func testArchivedAccessCountRequiresAuthenticationAndAnExactReceipt() {
        let line = "verify: ok authenticated previous_access=2"
        XCTAssertEqual(BackupInspection.parse(status: 0, output: line, usedPhrase: true),
                       .authenticatedWithAccessHistory(count: 2, savedMemory: false))
        XCTAssertEqual(BackupInspection.parse(status: 0, output: line, usedPhrase: false), .unavailable)
        XCTAssertEqual(BackupInspection.parse(status: 0, output: line + " guessed", usedPhrase: true), .unavailable)
        XCTAssertEqual(BackupInspection.parse(status: 0, output: "verify: ok authenticated previous_access=65", usedPhrase: true), .unavailable)
    }

    func testInputStaysOneBoundedLineWithoutTrimmingThePhrase() {
        XCTAssertTrue(BackupInspection.acceptsPhrase("  phrase with spaces  "))
        XCTAssertFalse(BackupInspection.acceptsPhrase("two\nlines"))
        XCTAssertFalse(BackupInspection.acceptsPhrase("embedded\0null"))
        XCTAssertFalse(BackupInspection.acceptsPhrase(String(repeating: "a", count: 513)))
    }

    func testReplacementRestoreRequiresExactSuccessAndDoesNotAssumeAnUnknownFailureChangedNothing() {
        let line = "restore-replacement: ok 5 files, grants not restored, re-enrol on this Mac"
        XCTAssertEqual(ReplacementRestoreOutcome.parse(status: 0, output: line), .restored)
        XCTAssertEqual(ReplacementRestoreOutcome.parse(status: 1, output: line), .unconfirmed)
        XCTAssertEqual(ReplacementRestoreOutcome.parse(status: 0, output: line + "\nother output"), .unconfirmed)
        XCTAssertEqual(ReplacementRestoreOutcome.parse(status: 1, output: "restore-replacement: refused bad_passphrase"), .refused)
        let failed = ReplacementRestoreOutcome.parse(status: 1, output: "restore-replacement: refused staged_missing")
        XCTAssertEqual(failed, .interrupted)
        XCTAssertTrue(failed.needsRecoveryReview)
        XCTAssertTrue(failed.message.contains("Keep the backup"))
    }

    func testInterruptedRestoreCannotContinueOrAssumeAnUntrustedReplyIsValid() {
        for code in ["restore_target_changed", "key_proof_mismatch", "promoted_missing", "journal_unreadable", "commit_unconfirmed"] {
            let line = "restore-replacement: refused " + code
            XCTAssertEqual(ReplacementRestoreOutcome.parse(status: 1, output: line), .interrupted)
            XCTAssertEqual(ReplacementRestoreOutcome.parse(status: 0, output: line), .unconfirmed)
            XCTAssertEqual(ReplacementRestoreOutcome.parse(status: 1, output: line + " detail"), .unconfirmed)
        }
        XCTAssertFalse(ReplacementRestoreOutcome.refused.needsRecoveryReview)
        XCTAssertTrue(ReplacementRestoreOutcome.unconfirmed.needsRecoveryReview)
    }
}
