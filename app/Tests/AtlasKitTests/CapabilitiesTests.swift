import XCTest
@testable import AtlasKit

final class CapabilitiesTests: XCTestCase {
    private func row(_ kind: String, _ id: String, _ state: String, asks: Bool = false) -> [String: Any] {
        ["kind": kind, "id": id, "state": state, "asks_first": asks]
    }

    func testOnlyWhatTheCoreSaysWorksIsShownAsWorking() {
        let response: [String: Any] = ["capabilities": [
            row("source", "documents", "on"), row("source", "mail", "not_set_up"), row("research", "public_web", "off"),
            row("action", "calendar.send_invitation", "available", asks: true), row("future", "health_ingestion", "not_built"),
        ]]
        guard case .loaded(let views) = Capabilities.from(response) else { return XCTFail("not loaded") }
        let groups = Capabilities.grouped(views)
        XCTAssertEqual(groups.map { $0.group }, [.works, .off, .notBuilt])
        XCTAssertEqual(groups[0].items.map { $0.title }, ["Documents", "Calendar: send invitation"])
        XCTAssertEqual(groups[1].items.map { $0.title }, ["Mail", "Searching the public web"])
        XCTAssertEqual(groups[2].items.map { $0.title }, ["Automatic HealthKit import"])
        XCTAssertEqual(views.first { $0.kind == "action" }?.stateLine, "Available. Atlas asks you first, every time.")
        XCTAssertEqual(views.first { $0.kind == "research" }?.stateLine, "Off. It stays off unless you turn it on.")
        XCTAssertEqual(views.first { $0.code == "mail" }?.stateLine, "Not set up on this Mac")
    }

    func testAnUnknownKindOrStateIsLeftOutAndNeverShownAsACode() {
        let response: [String: Any] = ["capabilities": [row("teleport", "x", "on"), row("source", "documents", "maybe")]]
        guard case .empty = Capabilities.from(response) else { return XCTFail("an unknown entry was shown") }
        guard case .unavailable = Capabilities.from(["nothing": 1]) else { return XCTFail("a malformed answer was shown") }
    }

    func testWorkflowActionApprovalMetadataIsRequiredAndNotGuessed() {
        let valid = row("action", "calendar.send_invitation", "available", asks: true)
        XCTAssertEqual(Capabilities.workflowActions(from: ["capabilities": [valid]])?.first?.asksFirst, true)
        XCTAssertNil(Capabilities.workflowActions(from: ["capabilities": [valid, valid]]))
        var invalid = valid
        invalid["asks_first"] = nil
        XCTAssertNil(Capabilities.workflowActions(from: ["capabilities": [invalid]]))
        invalid["asks_first"] = 1
        XCTAssertNil(Capabilities.workflowActions(from: ["capabilities": [invalid]]))
        invalid = valid
        invalid["state"] = "on"
        XCTAssertNil(Capabilities.workflowActions(from: ["capabilities": [invalid]]))
    }

    func testEveryStateHasPlainWordsWithoutUnderscores() {
        for state in ["on", "off", "available", "connected", "not_connected", "needs_attention", "not_set_up", "not_installed", "not_built"] {
            let view = CapabilityView(id: "c", kind: "connector", code: "files_webdav", state: state, asksFirst: false)
            XCTAssertFalse(view.stateLine.contains("_"), state)
            XCTAssertEqual(view.title, "Files webdav")
        }
    }
}

extension CapabilitiesTests {
    func testFirstUseDoesNotConfuseUnavailableRegistryWithMissingModel() {
        XCTAssertEqual(LocalModelSetupState.from(.loading), .checking)
        XCTAssertEqual(LocalModelSetupState.from(.unavailable(.coreUnreachable)), .unknown)
        let document = ["kind": "source", "id": "documents", "state": "on"]
        let missing = ["kind": "model", "id": "test-model", "state": "not_installed"]
        let installed = ["kind": "model", "id": "test-model", "state": "available"]
        XCTAssertEqual(LocalModelSetupState.from(Capabilities.from(["capabilities": [document, missing]])), .noneInstalled)
        let ready = ["kind": "feature", "id": "everyday_local_model", "state": "available"]
        let notReady = ["kind": "feature", "id": "everyday_local_model", "state": "not_installed"]
        XCTAssertEqual(LocalModelSetupState.from(Capabilities.from(["capabilities": [document, installed, ready]])), .installed)
        XCTAssertEqual(LocalModelSetupState.from(Capabilities.from(["capabilities": [document, installed, notReady]])), .otherModelOnly)
        XCTAssertEqual(LocalModelSetupState.from(Capabilities.from(["capabilities": [document, installed]])), .unknown)
    }
}

extension CapabilitiesTests {
    func testWorkspaceDiscoveryUsesOnlyAvailableRecordCapabilitiesAndNeverInfersSiblingAreas() {
        let wire: [String: Any] = ["capabilities": [
            ["kind": "records", "id": "notes", "state": "available"],
            ["kind": "records", "id": "projects", "state": "not_set_up"],
            ["kind": "action", "id": "calendar.create", "state": "available"],
            ["kind": "source", "id": "health", "state": "on"],
            ["kind": "records", "id": "finance", "state": "available"],
        ]]
        XCTAssertEqual(Capabilities.workspaceRecordCodes(Capabilities.from(wire)), ["notes", "finance"])
        XCTAssertTrue(Capabilities.workspaceRecordCodes(.unavailable(.coreUnreachable)).isEmpty)
    }
}
