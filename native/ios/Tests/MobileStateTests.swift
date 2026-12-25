import Foundation
import XCTest
import AtlasMacClient
@testable import AtlasIOS

private actor FixtureConnection: SignedAtlasCoreConnection {
    private(set) var paths: [String] = []
    private var acceptedBody: [String: Any] = [:]
    private var disconnected = false
    private let taskID = "device-task-1"
    private let sharedID = "shared-task-1"

    func disconnect() { disconnected = true }

    func request(method: String, path: String, body: Data?) async throws -> SignedCoreReply {
        paths.append(path)
        if disconnected { throw NativeCoreError.unavailable }
        switch (method, path) {
        case ("GET", "/v1/handoffs"):
            return try reply(["handoffs": [[
                "task_id": sharedID,
                "expires_at": ISO8601DateFormatter().string(from: Date().addingTimeInterval(600)),
                "question": "Synthetic shared question", "state": "completed"
            ]], "more": false])
        case ("POST", "/v1/tasks"):
            acceptedBody = try JSONSerialization.jsonObject(with: body ?? Data()) as? [String: Any] ?? [:]
            return try reply(task(), status: 201)
        case ("GET", "/v1/tasks/device-task-1"): return try reply(task())
        case ("GET", "/v1/tasks/device-task-1/answer"): return try reply(answer(taskID))
        case ("POST", "/v1/handoffs/read"):
            return try reply(["task_id": sharedID, "state": "completed", "answer": answer(sharedID)])
        default:
            XCTFail("Unexpected route \(method) \(path)")
            throw NativeCoreError.permission
        }
    }

    private func task() -> [String: Any] {
        ["task_id": taskID, "conversation_id": "device-thread-1",
         "idempotency_key": acceptedBody["idempotency_key"] ?? "", "source_scope": acceptedBody["source_scope"] ?? [],
         "state": "completed", "cancel_requested": false, "temporary": false]
    }

    private func answer(_ id: String) -> [String: Any] {
        ["task_id": id, "answer": "Synthetic confirmed answer", "verification": ["status": "verified", "citation_failures": []],
         "citations": [], "coverage": ["state": "complete", "searched": 1, "total": 1, "as_of": "2026-12-25T12:00:00Z"],
         "limitations": [], "not_searched": []]
    }

    private func reply(_ value: [String: Any], status: Int = 200) throws -> SignedCoreReply {
        SignedCoreReply(status: status, apiVersion: "1.1", body: try JSONSerialization.data(withJSONObject: value))
    }
}

final class MobileStateTests: XCTestCase {
    @MainActor func testDefaultDoesNotInventAHostOrEnableSending() async {
        let state = MobileState()
        state.draft = "Synthetic question"
        await state.refreshConnection()
        XCTAssertEqual(state.linkState, .unavailable)
        XCTAssertFalse(state.canSend)
        XCTAssertNil(state.handoffs)
    }

    @MainActor func testPairedOwnTaskUsesAuthorizedSubsetAndCurrentCoreAnswer() async {
        let fixture = FixtureConnection()
        let state = MobileState(session: MobileSession(verifiedConnection: fixture, allowedSources: ["documents", "finance"]))
        await state.refreshConnection()
        XCTAssertEqual(state.allowedSources, ["documents"])
        state.changeSource("finance", include: true)
        state.changeSource("documents", include: true)
        XCTAssertEqual(state.selectedSources, ["documents"])
        state.draft = "Synthetic question"
        XCTAssertTrue(state.canSend)
        await state.send()
        XCTAssertEqual(state.currentTurns.last?.answer?.answer, "Synthetic confirmed answer")
        let requests = await fixture.paths
        XCTAssertEqual(requests, ["/v1/handoffs", "/v1/tasks", "/v1/tasks/device-task-1", "/v1/tasks/device-task-1/answer"])
        XCTAssertFalse(requests.contains("/v1/consent"))
        state.pauseForeground()
        XCTAssertNil(state.currentTurns.last?.answer)
    }

    @MainActor func testHandoffUsesOnlyItsReadOnlyRouteAndClearsOnDisconnect() async {
        let fixture = FixtureConnection()
        let state = MobileState(session: MobileSession(verifiedConnection: fixture, allowedSources: ["mail"]))
        await state.refreshConnection()
        await state.openHandoff("shared-task-1")
        XCTAssertEqual(state.handoffAnswer?.answer?.answer, "Synthetic confirmed answer")
        let paths = await fixture.paths
        XCTAssertEqual(paths, ["/v1/handoffs", "/v1/handoffs/read"])
        XCTAssertTrue(state.turns.isEmpty)
        await fixture.disconnect()
        await state.refreshConnection()
        XCTAssertNil(state.handoffAnswer)
        XCTAssertNil(state.handoffs)
        XCTAssertFalse(state.isAuthorized)
    }

    @MainActor func testLocalAttachmentBlocksTextOnlySubmission() async throws {
        let fixture = FixtureConnection()
        let state = MobileState(session: MobileSession(verifiedConnection: fixture, allowedSources: ["documents"]))
        await state.refreshConnection()
        state.changeSource("documents", include: true)
        state.draft = "Ask about this file"
        state.attachment = try MobileAttachment(name: "synthetic.txt", data: Data("fixture".utf8), isImage: false)
        XCTAssertFalse(state.canSend)
        await state.send()
        let paths = await fixture.paths
        XCTAssertEqual(paths, ["/v1/handoffs"])
        state.attachment = nil
        XCTAssertTrue(state.canSend)
        XCTAssertThrowsError(try MobileAttachment(name: "empty.txt", data: Data(), isImage: false))
    }
}
