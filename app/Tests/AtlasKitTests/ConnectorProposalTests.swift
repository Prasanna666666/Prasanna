import XCTest
@testable import AtlasKit

/// UC-L12 from the Connections screen: the owner proposes a connector action that asks first, sees the exact payload, approves or declines; a payload
/// changed after the preview is never sent. A scripted Core stands in for the signed API (the Core side is tested end to end in
/// core/tests/test_connectors.py). Synthetic data only.
@MainActor
final class ConnectorProposalTests: XCTestCase {
    /// Behaves like the Core's Action Gateway: an approval is bound to the exact payload it was asked for and is single-use.
    final class ScriptedGateway: ActionClient {
        var acts: [(action: String, payload: [String: String], approvalID: String?)] = []
        var approvals: [String] = []
        var declines: [String] = []
        var oldBridgeReply = false
        var loseGrantReply = false
        var loseActionReply = false
        var substituteReceipt = false
        var receiptReads = 0
        private var recentReceipts: [[String: Any]] = []
        var ran: [[String: String]] = []
        private var pending: [String: [String: String]] = [:]
        private var granted: Set<String> = []
        private var next = 0

        func act(_ action: String, payload: [String: Any], approvalID: String?) throws -> [String: Any] {
            let exact = payload.compactMapValues { $0 as? String }
            acts.append((action, exact, approvalID))
            if let id = approvalID, granted.contains(id), pending[id] == exact {
                granted.remove(id); pending[id] = nil; ran.append(exact)
                recentReceipts = [[
                    "action": action, "idempotency_key": CoreClient.approvedActionKey(id),
                    "action_id": "demo-action", "status": "done",
                    "approval": ["reference": substituteReceipt ? "wrong-id" : id, "category": 1],
                ]]
                if loseActionReply { throw URLError(.timedOut) }
                if action == "home.unlock_door", !oldBridgeReply {
                    return ["status": "done", "result": ["done": true, "effect_state": "unlocked", "effect_reference": "fixture"]]
                }
                return ["status": "done"]
            }
            next += 1
            let id = "appr-\(next)"
            pending[id] = exact
            return ["status": "needs_approval", "approval_id": id, "category": action == "calendar.send_invitation" ? 1 : 4, "exact_payload": exact]
        }
        func approve(approvalID: String) throws -> Bool {
            approvals.append(approvalID)
            guard pending[approvalID] != nil else { return false }
            granted.insert(approvalID)
            if loseGrantReply { throw URLError(.timedOut) }
            return true
        }

        func actionReceipts() throws -> [String: Any] {
            receiptReads += 1
            return ["receipts": recentReceipts]
        }

        func declineApproval(_ approvalID: String) throws -> Bool {
            declines.append(approvalID)
            granted.remove(approvalID)
            return pending.removeValue(forKey: approvalID) != nil
        }
    }

    static let home: [String: Any] = [
        "id": "home", "title": "Home and devices", "summary": "s", "state": "connected", "read_scopes": ["device_state"],
        "writes": [["name": "control_device", "title": "Turn devices on or off and adjust them", "approval": "never"], ["name": "unlock_door", "title": "Unlock a door or disable an alarm", "approval": "always"]],
    ]

    private func unlockDraft() throws -> ConnectorActionDraft {
        let view = try XCTUnwrap(ConnectionsOutcome.view(from: Self.home))
        let change = try XCTUnwrap(ConnectorActionDraft.offered(for: view).first)
        return ConnectorActionDraft(connectorID: view.id, change: change, details: [.init(name: "door", value: "front")])
    }

    func testOnlyAConnectedConnectorsAskFirstChangesAreOfferedAndTheyNameTheCoreAction() throws {
        let view = try XCTUnwrap(ConnectionsOutcome.view(from: Self.home))
        XCTAssertEqual(ConnectorActionDraft.offered(for: view).map(\.name), ["unlock_door"])  // the reversible change runs without asking
        XCTAssertEqual(try unlockDraft().action, "home.unlock_door")
        var offline = Self.home; offline["state"] = "not_connected"
        XCTAssertEqual(ConnectorActionDraft.offered(for: try XCTUnwrap(ConnectionsOutcome.view(from: offline))), [])
    }

    func testProposingShowsTheExactPayloadWithTheConnectorsOwnTitleAndApprovingRunsExactlyThat() async throws {
        let core = ScriptedGateway()
        let step = try await ProposalRunner.propose(client: core, draft: try unlockDraft())
        guard case .needsApproval(var flow, let exact) = step else { return XCTFail("an unlock asks first") }
        XCTAssertEqual(flow.summary.title, "Unlock a door or disable an alarm")
        XCTAssertEqual(flow.summary.rows, [ApprovalRow(label: "Door", value: "front")])
        XCTAssertEqual(flow.summary.consequence, "This changes physical access or a safety system.")
        XCTAssertTrue(core.ran.isEmpty)  // nothing happened before the owner approved
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: exact)
        XCTAssertEqual(flow.state, .completed)
        XCTAssertEqual(core.ran, [["door": "front"]])
    }

    func testBareLegacyBridgeSuccessStaysUnconfirmed() async throws {
        let core = ScriptedGateway()
        core.oldBridgeReply = true
        guard case .needsApproval(var flow, let exact) = try await ProposalRunner.propose(client: core, draft: try unlockDraft()) else {
            return XCTFail("asks first")
        }
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: exact)
        XCTAssertEqual(flow.state, .failed(ProposalRunner.unknownOutcomeMessage))
        XCTAssertEqual(core.ran.count, 1)
        XCTAssertEqual(core.receiptReads, 0)
    }

    func testDetailsChangedAfterThePreviewInvalidateTheApprovalAndNothingIsSent() async throws {
        let core = ScriptedGateway()
        var draft = try unlockDraft()
        guard case .needsApproval(var flow, let exact) = try await ProposalRunner.propose(client: core, draft: draft) else { return XCTFail("asks first") }
        draft.details[0].value = "back"  // the owner edits the door after seeing the preview
        ProposalRunner.detailsChanged(&flow, to: draft)
        XCTAssertEqual(flow.state, .invalidated)
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: exact)
        XCTAssertEqual(flow.state, .invalidated)
        XCTAssertTrue(core.approvals.isEmpty)  // no approval was even recorded
        XCTAssertTrue(core.ran.isEmpty)
    }

    func testUnchangedDetailsKeepTheApprovalPending() async throws {
        let core = ScriptedGateway()
        let draft = try unlockDraft()
        guard case .needsApproval(var flow, _) = try await ProposalRunner.propose(client: core, draft: draft) else { return XCTFail("asks first") }
        ProposalRunner.detailsChanged(&flow, to: draft)
        XCTAssertEqual(flow.state, .pending)
    }

    func testAnApprovalThatIsNoLongerCurrentDoesNotSubmitAnAction() async throws {
        let core = ScriptedGateway()
        let change = ConnectorView.Change(title: "Update the title", approvalNote: "Always ask", asksFirst: true, name: "update_title")
        let draft = ConnectorActionDraft(connectorID: "example", change: change, details: [.init(name: "title", value: "Example")])
        guard case .needsApproval(var flow, let exact) = try await ProposalRunner.propose(client: core, draft: draft) else { return XCTFail("asks first") }
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: exact) { false }
        XCTAssertTrue(core.approvals.isEmpty)
        XCTAssertEqual(core.acts.count, 1)
        XCTAssertTrue(core.ran.isEmpty)
        XCTAssertEqual(flow.state, .failed(ProposalRunner.changedMessage))
    }

    func testARecordedApprovalIsWithdrawnIfThePreviewStopsBeingCurrentBeforeSubmission() async throws {
        let core = ScriptedGateway()
        guard case .needsApproval(var flow, let exact) = try await ProposalRunner.propose(client: core, draft: try unlockDraft()) else {
            return XCTFail("asks first")
        }
        let id = flow.summary.approvalID
        var checks = 0
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: exact) {
            checks += 1
            return checks == 1
        }
        XCTAssertEqual(core.approvals, [id])
        XCTAssertEqual(core.declines, [id])
        XCTAssertEqual(core.acts.count, 1)
        XCTAssertTrue(core.ran.isEmpty)
    }

    func testALostGrantReplyNeverSubmitsAndAttemptsToWithdrawTheUnusedApproval() async throws {
        let core = ScriptedGateway()
        core.loseGrantReply = true
        guard case .needsApproval(var flow, let exact) = try await ProposalRunner.propose(client: core, draft: try unlockDraft()) else {
            return XCTFail("asks first")
        }
        let id = flow.summary.approvalID
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: exact)
        XCTAssertEqual(core.approvals, [id])
        XCTAssertEqual(core.declines, [id])
        XCTAssertEqual(core.acts.count, 1)
        XCTAssertTrue(core.ran.isEmpty)
    }

    func testAPayloadTheCoreDidNotApproveIsReportedAsChangedAndNothingRan() async throws {
        let core = ScriptedGateway()
        guard case .needsApproval(var flow, _) = try await ProposalRunner.propose(client: core, draft: try unlockDraft()) else { return XCTFail("asks first") }
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: ["door": "back"])  // not the payload that was approved
        XCTAssertEqual(flow.state, .failed(ProposalRunner.changedMessage))
        XCTAssertTrue(core.ran.isEmpty)
        XCTAssertTrue(core.approvals.isEmpty)
    }

    func testTheCoreSetsTheApprovalDeadlineWithoutExtendingItOnArrival() throws {
        let start = Date(timeIntervalSince1970: 0)
        let outcome: [String: Any] = ["status": "needs_approval", "approval_id": "id-1", "category": 1,
            "exact_payload": ["to": "example"], "approval_expires_at": "1970-01-01T00:02:00+00:00"]
        let step = ProposalRunner.step(outcome, action: "mail.send", title: "Test", now: start)
        guard case .needsApproval(let flow, _) = step else { return XCTFail("expected approval") }
        XCTAssertEqual(flow.expiresAt, Date(timeIntervalSince1970: 120))
        XCTAssertTrue(flow.canApprove(now: Date(timeIntervalSince1970: 119)))
        XCTAssertFalse(flow.canApprove(now: Date(timeIntervalSince1970: 120)))
    }

    func testDecliningSendsNothing() async throws {
        let core = ScriptedGateway()
        guard case .needsApproval(var flow, let exact) = try await ProposalRunner.propose(client: core, draft: try unlockDraft()) else { return XCTFail("asks first") }
        XCTAssertTrue(flow.beginDeclining())
        XCTAssertEqual(flow.state, .declining)
        flow.declineFinished(confirmed: true)
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: exact)
        XCTAssertEqual(flow.state, .declined)
        XCTAssertTrue(core.approvals.isEmpty && core.ran.isEmpty)
    }

    func testAnIncompleteDraftIsNotSentAndSaysWhatToFix() async throws {
        let core = ScriptedGateway()
        var draft = try unlockDraft()
        draft.details = [.init(name: "door", value: " ")]
        guard case .refused(let why) = try await ProposalRunner.propose(client: core, draft: draft) else { return XCTFail("not sent") }
        XCTAssertEqual(why, "Fill in every detail.")
        draft.details = [.init(name: "door", value: "a"), .init(name: "Door", value: "b")]
        XCTAssertEqual(draft.problem(), "Each detail needs a different name.")
        draft.details = [.init(name: "door; x", value: "a")]
        XCTAssertNotNil(draft.problem())
        XCTAssertTrue(core.acts.isEmpty)
    }

    func testAConnectorApprovalIsInvalidatedByAChangedPayloadEvenThoughItIsNotABuiltInAction() {
        let summary = ApprovalDescriber.describe(approvalID: "a1", action: "home.unlock_door", payload: ["door": "front"], category: 4, title: "Unlock a door or disable an alarm")
        var flow = ApprovalFlow(summary: summary!, expiresAt: Date().addingTimeInterval(60))
        flow.payloadChanged(to: ["door": "back"])
        XCTAssertEqual(flow.state, .invalidated)
        XCTAssertNil(ApprovalDescriber.describe(approvalID: "a1", action: "home.unlock_door", payload: [:], category: 4))  // without a title it is never shown
    }
}

extension ConnectorProposalTests {
    @MainActor
    func testBookingConfirmationRequiresAnExactPaidTotalAndReference() {
        let terms: [String: Any] = ["total_minor": Int64(36000), "currency": "EUR"]
        let receipt: [String: Any] = ["booking_reference": "synthetic-ticket", "paid_minor": Int64(36000), "currency": "EUR"]
        XCTAssertTrue(ProposalRunner.bookingConfirmation(["result": receipt], approved: terms)?.contains("synthetic-ticket") == true)
        XCTAssertNil(ProposalRunner.bookingConfirmation(["result": ["booking_reference": "synthetic-ticket", "paid_minor": Int64(35000), "currency": "EUR"]], approved: terms))
        XCTAssertNil(ProposalRunner.bookingConfirmation(["result": [:]], approved: terms))
    }
}

extension ConnectorProposalTests {
    func testApprovedRequestUsesStableOpaqueKeyAndUnknownDoesNotClaimRefusal() throws {
        let approvalID = "0123456789abcdef"
        let key = CoreClient.approvedActionKey(approvalID)
        XCTAssertEqual(key, CoreClient.approvedActionKey(approvalID))
        XCTAssertEqual(key.count, 64)
        XCTAssertNotEqual(key, CoreClient.approvedActionKey("1123456789abcdef"))
        XCTAssertFalse(key.contains(approvalID))
        let step = ProposalRunner.step(["status": "failed", "code": "outcome_unknown"],
                                       action: "travel.book", title: nil, now: .now)
        guard case .refused(let text) = step else { return XCTFail("Must report the unknown result") }
        XCTAssertEqual(text, ProposalRunner.unknownOutcomeMessage)
    }
}

final class TravelBookingMoneyDisplayTests: XCTestCase {
    func testBookingDisplaysExactWholePartyAmountsWithoutChangingApprovalFingerprint() {
        let terms: [String: Any] = ["currency": "EUR", "total_minor": Int64(35499), "refund_fee_minor": Int64(1500)]
        guard let approval = ApprovalDescriber.describe(approvalID: "sample", action: "travel.book", payload: terms, category: 3, title: "Book travel") else {
            return XCTFail("Expected a described approval")
        }
        XCTAssertEqual(approval.rows.first(where: { $0.label == "Whole-party total" })?.value,
                       TravelBookingPreview.displayAmount(35499, currency: "EUR"))
        XCTAssertEqual(approval.rows.first(where: { $0.label == "Whole-party cancellation fee" })?.value,
                       TravelBookingPreview.displayAmount(1500, currency: "EUR"))
        XCTAssertEqual(approval.fingerprint, ApprovalDescriber.payloadFingerprint(terms))
        XCTAssertTrue(TravelBookingPreview.displayAmount(35499, currency: "JPY").contains("(JPY)"))
        XCTAssertTrue(TravelBookingPreview.displayAmount(35499, currency: "ZZZ").hasSuffix("ZZZ minor units"))
    }

    func testConnectorAmountDisplaysExactZeroAndThreeDigitCurrencies() {
        let locale = Locale(identifier: "en_US_POSIX")
        let yen = TravelBookingPreview.displayAmount(25_001, currency: "JPY", locale: locale)
        XCTAssertTrue(yen.replacingOccurrences(of: ",", with: "").contains("25001 (JPY)"))
        XCTAssertTrue(TravelBookingPreview.displayAmount(25_001, currency: "KWD", locale: locale).contains("25.001"))
        XCTAssertTrue(TravelBookingPreview.displayAmount(103, currency: "BHD", locale: locale).contains("0.103"))
        XCTAssertTrue(TravelBookingPreview.displayAmount(1, currency: "ZZZ", locale: locale).hasSuffix("ZZZ minor units"))
    }

}

extension ConnectorProposalTests {
    func testLostActionReplyUsesTheExactReadOnlyReceiptAndNeverResubmits() async throws {
        for wrong in [false, true] {
            let client = ScriptedGateway()
            client.loseActionReply = true
            client.substituteReceipt = wrong
            let action = "calendar.send_invitation"
            let payload = ["to": "example.invalid"]
            let raw = try client.act(action, payload: payload, approvalID: nil)
            guard case .needsApproval(var flow, let exact) = ProposalRunner.step(raw, action: action, title: nil, now: .now) else {
                return XCTFail("Invitation needs approval")
            }
            await ProposalRunner.approve(client: client, flow: &flow, exactPayload: exact)
            XCTAssertEqual(client.receiptReads, 1)
            XCTAssertEqual(client.acts.count, 2)  // one proposal, one submission
            XCTAssertEqual(client.ran.count, 1)
            XCTAssertEqual(flow.state, wrong ? .failed(ProposalRunner.unknownOutcomeMessage) : .completed)
        }
    }

    func testExpiryWhileWaitingForGrantNeverDispatchesEvenIfTheGrantWasRecorded() async throws {
        let client = ScriptedGateway()
        let draft = try unlockDraft()
        guard case .needsApproval(var flow, let exact) = try await ProposalRunner.propose(client: client, draft: draft) else {
            return XCTFail("Expected pending exact approval")
        }
        let expiry = flow.expiresAt
        await ProposalRunner.approve(client: client, flow: &flow, exactPayload: exact,
                                    now: expiry.addingTimeInterval(-1), clock: { expiry })
        XCTAssertEqual(client.acts.count, 1)
        XCTAssertEqual(client.declines.count, 1)
        XCTAssertTrue(client.ran.isEmpty)
    }
}
