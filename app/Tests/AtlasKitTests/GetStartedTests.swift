import XCTest
@testable import AtlasKit

/// First-run consent is opt-in: nothing is enabled until the owner chooses it, and continuing with nothing is valid.
final class GetStartedTests: XCTestCase {
    func testTheDefaultChoiceEnablesNothing() {
        let choice = GetStartedChoice()
        XCTAssertFalse(choice.documents)
        XCTAssertFalse(choice.mail)
        XCTAssertEqual(choice.sources, [])
    }

    func testContinuingWithNothingSelectedIsValidAndMakesNoRequestSoNoGrantCanExist() {
        let none = GetStartedChoice()
        XCTAssertTrue(none.canContinue)
        XCTAssertNil(GetStartedFlow.request(for: none))
    }

    func testOneSourceEnablesOnlyThatSource() {
        XCTAssertEqual(GetStartedFlow.request(for: GetStartedChoice(documents: true)), ["documents"])
        XCTAssertEqual(GetStartedFlow.request(for: GetStartedChoice(mail: true)), ["mail"])
    }

    func testBothSourcesEnableBothInAFixedOrder() {
        XCTAssertEqual(GetStartedFlow.request(for: GetStartedChoice(documents: true, mail: true)), ["documents", "mail"])
    }

    func testRetriesDoNotReRequestExistingAtlasGrants() {
        let choice = GetStartedChoice(documents: true, mail: true)
        XCTAssertEqual(GetStartedFlow.request(for: choice, alreadyEnabled: ["documents"]), ["mail"])
        XCTAssertNil(GetStartedFlow.request(for: choice, alreadyEnabled: ["documents", "mail"]))
    }

    func testGetStartedDependsOnlyOnExplicitCompletionNotOnSourceChoices() {
        XCTAssertTrue(GetStartedFlow.needsGetStarted(completedOnce: false))
        XCTAssertFalse(GetStartedFlow.needsGetStarted(completedOnce: true))
    }
}

extension GetStartedTests {
    func testEveryOfferedDomainIsOffByDefaultAndOnlyExplicitKnownChoicesAreSent() {
        var choice = GetStartedChoice()
        XCTAssertTrue(choice.sources.isEmpty)
        for source in GetStartedChoice.orderedTypes.reversed() { choice.set(source, on: true) }
        choice.set("mail_attachment", on: true)
        XCTAssertEqual(choice.sources, GetStartedChoice.orderedTypes)
        choice.retainOffered(["mail", "photos", "health"])
        XCTAssertEqual(GetStartedFlow.request(for: choice), ["mail", "photos", "health"])
    }

    func testLiveScopeRequiresBothRecordedConsentAndConfirmedSystemAccess() {
        let grants: [[String: Any]] = [
            ["source_type": "mail", "revoked": false], ["source_type": "photos", "revoked": false],
            ["source_type": "notes", "revoked": true], ["source_type": "contacts", "revoked": false],
        ]
        let local = SourcePermission.states(in: ["sources": [
            ["source_type": "mail", "os_access": "granted"], ["source_type": "photos", "os_access": "missing"],
            ["source_type": "notes", "os_access": "granted"],
        ]])
        XCTAssertEqual(SourcePermission.usable(grants, within: local).compactMap { $0["source_type"] as? String }, ["mail"])
        let duplicate = SourcePermission.states(in: ["sources": [
            ["source_type": "mail", "os_access": "granted"], ["source_type": "mail", "os_access": "granted"],
        ]])
        XCTAssertEqual(duplicate["mail"], .unknown)
    }
}

extension GetStartedTests {
    func testIndexProgressUsesFreshPermittedSourcesAndShowsActualQueue() throws {
        let wire: [String: Any] = ["sources": [
            ["source_type": "mail", "indexed": 2, "total": 10, "pending": 4, "state": "building"],
            ["source_type": "finance", "indexed": 3, "total": 3, "pending": 0, "state": "idle"],
        ]]
        let row = try XCTUnwrap(IndexSourceProgress.rows(wire, permitted: ["mail"]).first)
        XCTAssertEqual(row.id, "mail")
        XCTAssertEqual(row.line, "Read 2 of 10 found so far. 4 queued.")
        XCTAssertTrue(IndexSourceProgress.rows(wire, permitted: []).isEmpty)
    }
}
