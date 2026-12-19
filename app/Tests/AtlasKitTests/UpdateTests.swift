import XCTest
@testable import AtlasKit

final class UpdateTests: XCTestCase {
    func testUnconfirmedSelectionNeverClaimsTheEarlierVersionWasKept() {
        let response = ["refused": "update_outcome_unconfirmed"]
        XCTAssertFalse(UpdateOutcome.result(response).succeeded)
        XCTAssertEqual(UpdateOutcome.result(response).message, UpdateOutcome.unknownOutcome)
        XCTAssertTrue(UpdateOutcome.refusal("update_authority_lost").contains("current version was kept"))
    }

    func testTheInstalledVersionAndRollbackAreShownAndAnUnmanagedInstallSaysSo() {
        guard case .loaded(let managed) = UpdateOutcome.status(["installed": "1.1.0", "can_roll_back": true]) else { return XCTFail() }
        XCTAssertEqual(managed.installedLine, "Version selected by the updater: Atlas 1.1.0. This doesn’t identify the copy currently open.")
        XCTAssertTrue(managed.canRollBack)
        guard case .loaded(let unmanaged) = UpdateOutcome.status(["installed": NSNull(), "can_roll_back": false]) else { return XCTFail() }
        XCTAssertEqual(unmanaged.installedLine, "This copy of Atlas is not installed through the updater.")
        guard case .unavailable(.unknownState) = UpdateOutcome.status([:]) else { return XCTFail() }  // a response without the facts fails safe
    }

    func testEveryRefusalIsExplainedInPlainWords() {
        let codes = ["bad_signature", "bad_manifest", "bad_version", "bad_artefact", "unsafe_artefact", "artefact_does_not_match_manifest", "not_newer", "version_already_on_disk", "unhealthy_rolled_back", "unhealthy_first_install", "nothing_to_roll_back_to", "bad_release_folder", "something_new"]
        for code in codes {
            let text = UpdateOutcome.refusal(code)
            XCTAssertFalse(text.contains("_"), "\(code) must not leak a code to the screen")
            XCTAssertFalse(text.isEmpty)
        }
        XCTAssertTrue(UpdateOutcome.refusal("bad_signature").contains("not signed"))
        XCTAssertEqual(UpdateOutcome.refusal("something_new"), UpdateOutcome.unknownOutcome)
        XCTAssertTrue(UpdateOutcome.refusal("unhealthy_rolled_back").contains("kept the current version"))
        XCTAssertTrue(UpdateOutcome.refusal("unhealthy_first_install").contains("No version was activated"))
    }

    func testAnInstallDisclosesTheNewCopyHasNotLaunchedAndARefusalIsNotSuccess() {
        let ok = UpdateOutcome.result(["installed": "1.2.0", "restart_needed": true])
        XCTAssertTrue(ok.succeeded)
        XCTAssertEqual(ok.message, "The updater selected Atlas 1.2.0. The new copy hasn’t been opened or tested here.")
        let refused = UpdateOutcome.result(["installed": NSNull(), "restart_needed": false, "refused": "not_newer"])
        XCTAssertFalse(refused.succeeded)
        XCTAssertEqual(refused.message, "That update is not newer than the version you have.")
        XCTAssertFalse(UpdateOutcome.result([:]).succeeded)
        XCTAssertFalse(UpdateOutcome.result(["installed": "1.2.0"]).succeeded)
        XCTAssertEqual(UpdateOutcome.result([:]).message, UpdateOutcome.unknownOutcome)
    }
}
