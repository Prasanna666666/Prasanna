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
        case ("POST", "/v1/sync"):   // UC-L16: the Core's ruling on what the phone keeps, as it sends it to a paired phone
            return try reply(["results": [Any](), "cache": ["keep": ["notes"], "wipe": false, "reason": "",
                                                          "expires_at": ISO8601DateFormatter().string(from: Date().addingTimeInterval(600))]])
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
        await state.send()  // NA-73: nothing is connected, so one plain line is the reply and nothing is sent
        XCTAssertEqual(state.currentTurns.last?.issue, "No source is connected yet.")
        XCTAssertNil(state.currentTurns.last?.task)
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
        XCTAssertEqual(requests, ["/v1/handoffs", "/v1/sync", "/v1/tasks", "/v1/tasks/device-task-1", "/v1/tasks/device-task-1/answer"])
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
        XCTAssertEqual(paths, ["/v1/handoffs", "/v1/sync", "/v1/handoffs/read"])
        XCTAssertTrue(state.turns.isEmpty)
        await fixture.disconnect()
        await state.refreshConnection()
        XCTAssertNil(state.handoffAnswer)
        XCTAssertNil(state.handoffs)
        XCTAssertFalse(state.isAuthorized)
    }

    @MainActor func testFailedPairingRemovalKeepsTheVerifiedSession() {
        let state = MobileState(session: MobileSession(verifiedConnection: FixtureConnection(), allowedSources: ["mail"]))
        state.forgetPairing { throw NativeCoreError.failed }
        XCTAssertTrue(state.hasConnectionInput)
        XCTAssertNotNil(state.session)
        XCTAssertEqual(state.pairingNotice, "The pairing could not be removed from this iPhone. Nothing was cleared; try again.")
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
        XCTAssertEqual(paths, ["/v1/handoffs", "/v1/sync"])
        state.attachment = nil
        XCTAssertTrue(state.canSend)
        // CHAT-03: a photo is looked at on the phone; until something is recognised there is nothing to send.
        let blank = UIGraphicsImageRenderer(size: CGSize(width: 900, height: 400)).image { context in
            UIColor.white.setFill(); context.fill(CGRect(x: 0, y: 0, width: 900, height: 400))
            ("Oat drink" as NSString).draw(at: CGPoint(x: 60, y: 140), withAttributes: [.font: UIFont.systemFont(ofSize: 90), .foregroundColor: UIColor.black])
        }
        state.draft = ""
        state.attach(try MobileAttachment(name: "photo.png", data: try XCTUnwrap(blank.pngData()), isImage: true))
        XCTAssertTrue(state.isLooking); XCTAssertFalse(state.canSend)
        for _ in 0..<600 where state.isLooking { try await Task.sleep(nanoseconds: 100_000_000) }
        XCTAssertTrue(state.photoSeen?.contains("Oat drink") == true, state.photoSeen ?? "nothing seen")
        XCTAssertTrue(state.canSend, "a photo alone is a question")
        XCTAssertThrowsError(try MobileAttachment(name: "empty.txt", data: Data(), isImage: false))
    }
}

/// A task that is still being written the first time it is asked for, and finished the second time.
private actor WritingConnection: SignedAtlasCoreConnection {
    private var key = ""
    private var asked = 0
    func request(method: String, path: String, body: Data?) async throws -> SignedCoreReply {
        switch (method, path) {
        case ("GET", "/v1/handoffs"): return try reply(["handoffs": [Any](), "more": false])
        case ("POST", "/v1/tasks"):
            let sent = try JSONSerialization.jsonObject(with: body ?? Data()) as? [String: Any]
            key = sent?["idempotency_key"] as? String ?? ""
            return try reply(task("queued"), status: 201)
        case ("GET", "/v1/tasks/writing-1"):
            asked += 1
            return try reply(task(asked == 1 ? "running" : "completed"))
        case ("GET", "/v1/tasks/writing-1/events?after=0"):
            let lines = #"data: {"seq":1,"task_id":"writing-1","type":"partial_answer","delta":"First words"}"#
            return SignedCoreReply(status: 200, apiVersion: "1.1", body: Data(lines.utf8))
        case ("GET", "/v1/tasks/writing-1/answer"):
            return try reply(["task_id": "writing-1", "answer": "The finished answer", "verification": ["status": "verified", "citation_failures": [Any]()],
                              "citations": [Any](), "coverage": ["state": "complete", "searched": 1, "total": 1, "as_of": "2026-12-25T12:00:00Z"],
                              "limitations": [Any](), "not_searched": [Any]()])
        default: throw NativeCoreError.permission
        }
    }
    private func task(_ state: String) -> [String: Any] {
        ["task_id": "writing-1", "conversation_id": "writing-thread", "idempotency_key": key, "source_scope": ["documents"],
         "state": state, "cancel_requested": false, "temporary": false]
    }
    private func reply(_ value: [String: Any], status: Int = 200) throws -> SignedCoreReply {
        SignedCoreReply(status: status, apiVersion: "1.1", body: try JSONSerialization.data(withJSONObject: value))
    }
}

final class PhoneBehaviourTests: XCTestCase {
    // CHAT-02: the words appear while the Core writes, and the finished answer replaces them.
    @MainActor func testTheAnswerIsShownWhileItIsWrittenAndThenReplaced() async throws {
        let state = MobileState(session: MobileSession(verifiedConnection: WritingConnection(), allowedSources: ["documents"]))
        await state.refreshConnection()
        state.changeSource("documents", include: true)
        state.draft = "Synthetic question"
        let sending = Task { await state.send() }
        var early = ""
        for _ in 0..<80 where early.isEmpty {
            try await Task.sleep(nanoseconds: 50_000_000)
            early = state.currentTurns.last?.streamed.text ?? ""
        }
        XCTAssertEqual(early, "First words")
        XCTAssertNil(state.currentTurns.last?.answer)
        await sending.value
        XCTAssertEqual(state.currentTurns.last?.answer?.answer, "The finished answer")
    }

    // NOT-01: each switch stops its own kind of notice and no other; the first switch stops all of them.
    func testEachNoticeSwitchStopsOnlyItsOwnKind() {
        let store = UserDefaults.standard
        let keys = AtlasPreferences.Notice.allCases.map(\.key) + [AtlasPreferences.notifyAllKey]
        let kept = keys.map { store.object(forKey: $0) }
        defer { for (key, value) in zip(keys, kept) { store.set(value, forKey: key) } }
        keys.forEach { store.removeObject(forKey: $0) }
        XCTAssertTrue(AtlasPreferences.Notice.allCases.allSatisfy { AtlasPreferences.notifies($0) })
        for off in AtlasPreferences.Notice.allCases {
            store.set(false, forKey: off.key)
            XCTAssertEqual(AtlasPreferences.Notice.allCases.filter { !AtlasPreferences.notifies($0) }, [off])
            store.set(true, forKey: off.key)
        }
        store.set(false, forKey: AtlasPreferences.notifyAllKey)
        XCTAssertFalse(AtlasPreferences.Notice.allCases.contains { AtlasPreferences.notifies($0) })
        XCTAssertEqual(LocalNotifier.notice(forInsightKind: "money"), .bills)
        XCTAssertEqual(LocalNotifier.notice(forInsightKind: "travel"), .trips)
        XCTAssertNil(LocalNotifier.notice(forInsightKind: "papers"))
    }
}

final class TailscaleEndpointTests: XCTestCase {
    func testAcceptsTailscaleMagicDNSAndTailnetIPv4() {
        XCTAssertTrue(isTailscaleAddress("https://atlas-host.tailnet-name.ts.net"))
        XCTAssertTrue(isTailscaleAddress("http://100.90.12.4:8000"))
    }
    func testRejectsOrdinaryLANAndPublicHosts() {
        XCTAssertFalse(isTailscaleAddress("http://192.168.1.20:8000"))
        XCTAssertFalse(isTailscaleAddress("https://example.com"))
        XCTAssertFalse(isTailscaleAddress("https://evilts.net"))
    }
}
