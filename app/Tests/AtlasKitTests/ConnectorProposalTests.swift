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
        var ran: [[String: String]] = []
        private var pending: [String: [String: String]] = [:]
        private var granted: Set<String> = []
        private var next = 0

        func act(_ action: String, payload: [String: Any], approvalID: String?) throws -> [String: Any] {
            let exact = payload.compactMapValues { $0 as? String }
            acts.append((action, exact, approvalID))
            if let id = approvalID, granted.contains(id), pending[id] == exact {
                granted.remove(id); pending[id] = nil; ran.append(exact)
                return ["status": "done"]
            }
            next += 1
            let id = "appr-\(next)"
            pending[id] = exact
            return ["status": "needs_approval", "approval_id": id, "category": 4, "exact_payload": exact]
        }
        func approve(approvalID: String) throws -> Bool { approvals.append(approvalID); guard pending[approvalID] != nil else { return false }; granted.insert(approvalID); return true }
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
        XCTAssertEqual(core.approvals, [flow.summary.approvalID])
        XCTAssertEqual(core.acts.count, 1)
        XCTAssertTrue(core.ran.isEmpty)
        XCTAssertEqual(flow.state, .failed(ProposalRunner.changedMessage))
    }

    func testAPayloadTheCoreDidNotApproveIsReportedAsChangedAndNothingRan() async throws {
        let core = ScriptedGateway()
        guard case .needsApproval(var flow, _) = try await ProposalRunner.propose(client: core, draft: try unlockDraft()) else { return XCTFail("asks first") }
        await ProposalRunner.approve(client: core, flow: &flow, exactPayload: ["door": "back"])  // not the payload that was approved
        XCTAssertEqual(flow.state, .failed(ProposalRunner.changedMessage))
        XCTAssertTrue(core.ran.isEmpty)
    }

    func testDecliningSendsNothing() async throws {
        let core = ScriptedGateway()
        guard case .needsApproval(var flow, let exact) = try await ProposalRunner.propose(client: core, draft: try unlockDraft()) else { return XCTFail("asks first") }
        flow.declined()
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
