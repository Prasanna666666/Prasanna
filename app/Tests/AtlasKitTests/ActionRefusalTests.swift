import XCTest
@testable import AtlasKit

/// A change the Core refused before writing is explained to the owner by its code; anything else keeps the plain fallback, and no code name is shown.
final class ActionRefusalTests: XCTestCase {
    func testARefusalWithAKnownCodeSaysWhatToFixAndNothingWasSaved() {
        let message = ActionRefusal.message(["status": "refused", "code": "ambiguous_time"], fallback: "Atlas could not add that.")
        XCTAssertTrue(message.contains("time zone"))
        XCTAssertFalse(message.contains("ambiguous_time"))
        XCTAssertEqual(ActionRefusal.message(["status": "refused", "code": "bad_time_range"], fallback: "x"), "The end is before the start. Nothing was saved.")
        XCTAssertTrue(ActionRefusal.message(["status": "refused", "code": "conflict"], fallback: "x").contains("Reload"))
    }

    func testAnyOtherOutcomeKeepsThePlainFallback() {
        XCTAssertEqual(ActionRefusal.message(["status": "failed", "code": "handler_failed"], fallback: "Atlas could not add that."), "Atlas could not add that.")
        XCTAssertEqual(ActionRefusal.message(["status": "refused", "code": "something_new"], fallback: "Atlas could not add that."), "Atlas could not add that.")
        XCTAssertEqual(ActionRefusal.message([:], fallback: "Atlas could not remove that."), "Atlas could not remove that.")
    }
}

extension ActionRefusalTests {
    func testUnconfirmedResultDoesNotEchoProviderDiagnosticsOrSuggestImmediateRetry() {
        let raw: [String: Any] = ["status": "failed", "code": "outcome_unknown",
                                  "result": ["detail": "SYNTHETIC_STACK_TRACE"]]
        let message = ActionRefusal.message(raw, fallback: "Couldn’t finish.")
        XCTAssertTrue(message.contains("Check the current state before trying again"))
        XCTAssertFalse(message.contains("SYNTHETIC_STACK_TRACE"))
    }
}
