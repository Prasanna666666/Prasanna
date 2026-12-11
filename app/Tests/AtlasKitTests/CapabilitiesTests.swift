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
        XCTAssertEqual(groups[2].items.map { $0.title }, ["Importing your Health data"])
        XCTAssertEqual(views.first { $0.kind == "action" }?.stateLine, "Available. Atlas asks you first, every time.")
        XCTAssertEqual(views.first { $0.kind == "research" }?.stateLine, "Off. It stays off unless you turn it on.")
        XCTAssertEqual(views.first { $0.code == "mail" }?.stateLine, "Not set up on this Mac")
    }

    func testAnUnknownKindOrStateIsLeftOutAndNeverShownAsACode() {
        let response: [String: Any] = ["capabilities": [row("teleport", "x", "on"), row("source", "documents", "maybe")]]
        guard case .empty = Capabilities.from(response) else { return XCTFail("an unknown entry was shown") }
        guard case .unavailable = Capabilities.from(["nothing": 1]) else { return XCTFail("a malformed answer was shown") }
    }

    func testEveryStateHasPlainWordsWithoutUnderscores() {
        for state in ["on", "off", "available", "connected", "not_connected", "needs_attention", "not_set_up", "not_installed", "not_built"] {
            let view = CapabilityView(id: "c", kind: "connector", code: "files_webdav", state: state, asksFirst: false)
            XCTAssertFalse(view.stateLine.contains("_"), state)
            XCTAssertEqual(view.title, "Files webdav")
        }
    }
}
