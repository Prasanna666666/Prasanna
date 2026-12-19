import AtlasKit
import XCTest

final class AskSourcesTests: XCTestCase {
    func testRestrictedGrantsAreNeverIncludedWithoutAnExplicitOneQuestionChoice() {
        var choice = AskSources()
        let enabled = ["documents", "finance", "mail", "health", "documents"]
        XCTAssertEqual(choice.selected(within: enabled), ["documents", "mail"])
        choice.set("finance", included: true, within: enabled)
        choice.set("mail", included: false, within: enabled)
        XCTAssertEqual(choice.selected(within: enabled), ["documents", "finance"])
        XCTAssertEqual(choice.selected(within: enabled, documentReview: true), ["documents", "mail"])
        XCTAssertEqual(choice.selected(within: ["documents", "health"]), ["documents"])
        choice.reset()
        XCTAssertEqual(choice.selected(within: enabled), ["documents", "mail"])
    }

    func testCarriedChoiceDoesNotExpandWhenNewSourcesBecomeAvailable() {
        var choice = AskSources(only: ["documents", "finance"])
        XCTAssertEqual(choice.selected(within: ["documents", "mail", "finance", "health"]), ["documents", "finance"])
        XCTAssertEqual(choice.selected(within: ["documents", "mail"]), ["documents"])
        choice.set("mail", included: true, within: ["documents", "mail"])
        XCTAssertEqual(choice.selected(within: ["documents", "mail", "health"]), ["documents", "mail"])
        choice.reset()
        XCTAssertEqual(choice.selected(within: ["documents", "mail", "calendar", "health"]), ["documents", "mail", "calendar"])
    }

    func testASelectionCannotGrantAccess() {
        var choice = AskSources()
        choice.set("finance", included: true, within: ["documents"])
        XCTAssertEqual(choice.selected(within: ["documents", "finance"]), ["documents"])
    }
}


extension AskSourcesTests {
    func testPrivateChoiceCannotFollowAnEditedDraftOrAReauthorizedSource() {
        XCTAssertNil(PrivateAskBinding(draft: "  ", grantID: "grant-a"))
        XCTAssertNil(PrivateAskBinding(draft: "My recent readings", grantID: nil))
        let binding = PrivateAskBinding(draft: "My recent readings", grantID: "grant-a")
        XCTAssertEqual(binding?.permits(draft: "My recent readings", grantID: "grant-a"), true)
        XCTAssertEqual(binding?.permits(draft: "Another question", grantID: "grant-a"), false)
        XCTAssertEqual(binding?.permits(draft: "My recent readings", grantID: "grant-b"), false)
        XCTAssertEqual(binding?.permits(draft: "My recent readings", grantID: nil), false)
    }
}

extension AskSourcesTests {
    func testInputBudgetCountsUnicodeScalarsAndNeverTruncates() {
        let allowed = String(repeating: "😀", count: 4000)
        XCTAssertEqual(AskDraft.accepted(" \n\(allowed)  "), allowed)
        XCTAssertFalse(AskDraft.isTooLong(allowed))
        XCTAssertNil(AskDraft.accepted(allowed + "x"))
        XCTAssertTrue(AskDraft.isTooLong(allowed + "x"))
        let combining = String(repeating: "e\u{301}", count: 2000)
        XCTAssertEqual(AskDraft.accepted(combining), combining)
        XCTAssertNil(AskDraft.accepted(combining + "x"))
        XCTAssertNil(AskDraft.accepted(" \n "))
    }
}

extension AskSourcesTests {
    func testGrantChangeCannotBroadenAnExistingDraft() {
        let before = [
            ["source_type": "mail", "grant_id": "mail-original"],
            ["source_type": "travel", "grant_id": "trip-existing"],
            ["source_type": "finance", "grant_id": "private-existing"]
        ]
        let after = [
            ["source_type": "mail", "grant_id": "mail-renewed"],
            ["source_type": "travel", "grant_id": "trip-existing"],
            ["source_type": "finance", "grant_id": "private-existing"],
            ["source_type": "documents", "grant_id": "documents-new"]
        ]
        let draft = AskSources.preservingDraft(["mail", "travel", "finance"], before: before, after: after)
        XCTAssertEqual(draft.selected(within: ["documents", "mail", "travel", "finance"]), ["travel"])
    }
}
