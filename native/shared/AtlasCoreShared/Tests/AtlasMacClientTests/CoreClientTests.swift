import AtlasMacClient
import Foundation
import XCTest

// Explicitly synthetic transport. No credentials, real records or connection.
private actor FixtureConnection: SignedOwnerCoreConnection {
    struct Call: Sendable { let method: String; let path: String; let body: Data? }
    var replies: [SignedCoreReply]
    var calls: [Call] = []
    init(_ replies: [SignedCoreReply]) { self.replies = replies }
    func request(method: String, path: String, body: Data?) async throws -> SignedCoreReply {
        calls.append(Call(method: method, path: path, body: body))
        guard !replies.isEmpty else { throw NativeCoreError.unavailable }
        return replies.removeFirst()
    }
    func observed() -> [Call] { calls }
}

private func reply(_ text: String, version: String? = "1.1", status: Int = 200) -> SignedCoreReply {
    SignedCoreReply(status: status, apiVersion: version, body: Data(text.utf8))
}
private let consentJSON = """
{"grants":[{"grant_id":"grant-documents-1","source_type":"documents","revoked":false,"expires_at":null}],
"sources":[{"source_type":"documents","os_access":"granted"}]}
"""
private let taskJSON = """
{"task_id":"task-12345","conversation_id":"conversation-1","idempotency_key":"request-123","state":"queued",
"source_scope":["documents"],"temporary":true,"cancel_requested":false}
"""

final class CoreClientTests: XCTestCase {
    func testOwnerQuestionUsesCoreIdentityAndExactExistingContract() async throws {
        let connection = FixtureConnection([reply(consentJSON), reply(taskJSON, status: 201)])
        let client = NativeCoreClient(connection: connection)
        let task = try await client.submit(TaskRequest(objective: "Synthetic question", sourceScope: ["documents"],
            idempotencyKey: "request-123", followUpOf: "earlier-123", temporary: true))
        XCTAssertEqual(task.taskId, "task-12345")
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/consent", "/v1/tasks"])
        let body = try XCTUnwrap(calls.last?.body)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["idempotency_key"] as? String, "request-123")
        XCTAssertEqual(json["follow_up_of"] as? String, "earlier-123")
        XCTAssertEqual(json["temporary"] as? Bool, true)
        XCTAssertEqual(json["source_scope"] as? [String], ["documents"])
        XCTAssertNil(json["approval_id"])
    }
    func testUnselectedOrUnavailableGrantCannotSubmitQuestion() async throws {
        let connection = FixtureConnection([reply(consentJSON)])
        let client = NativeCoreClient(connection: connection)
        do {
            _ = try await client.submit(TaskRequest(objective: "Synthetic question", sourceScope: ["photos"]))
            XCTFail("Should refuse before requesting a task")
        } catch { XCTAssertEqual(error as? NativeCoreError, .permission) }
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/consent"])
    }
    func testUpdateControlUsesTheOwnerUpdateRoutesAndReportsARefusal() async throws {
        let connection = FixtureConnection([
            reply(#"{"installed":"1.0.0","can_roll_back":false}"#),
            reply(#"{"installed":null,"restart_needed":false,"refused":"bad_signature"}"#),
            reply(#"{"installed":"0.9.0","restart_needed":true}"#)])
        let client = NativeCoreClient(connection: connection)
        let status = try await client.updateStatus()
        XCTAssertEqual(status.installed, "1.0.0")
        let refused = try await client.installUpdate(folder: "/synthetic/release")
        XCTAssertEqual(refused.refused, "bad_signature")
        let back = try await client.rollBackUpdate()
        XCTAssertTrue(back.restartNeeded)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/app/updates", "/v1/app/updates/install", "/v1/app/updates/rollback"])
    }
    func testPairedDeviceCannotUpdate() async throws {
        let connection = FixtureConnection([])
        let client = NativeCoreClient(connection: connection, role: .pairedDevice(allowedSources: ["documents"]))
        do { _ = try await client.installUpdate(folder: "/synthetic/release"); XCTFail("Expected refusal") }
        catch { XCTAssertEqual(error as? NativeCoreError, .permission) }
        let calls = await connection.observed()
        XCTAssertTrue(calls.isEmpty)
    }
    func testVersionMismatchNeverProducesTaskOrConsent() async throws {
        let connection = FixtureConnection([reply(consentJSON, version: "1.0")])
        do { _ = try await NativeCoreClient(connection: connection).consent(); XCTFail("Expected failure") }
        catch { XCTAssertEqual(error as? NativeCoreError, .unsupportedVersion) }
    }
    func testTodayAndHistoryUseExistingOwnerQueries() async throws {
        let briefing = """
        {"latest":null,"next_at":null,"timezone":"Europe/Amsterdam"}
        """
        let history = """
        {"items":[],"more":false,"retention":"kept_until_deleted"}
        """
        let connection = FixtureConnection([reply(briefing), reply(history)])
        let client = NativeCoreClient(connection: connection)
        let current = try await client.briefing()
        let past = try await client.history(query: "Synthetic", view: .archived)
        XCTAssertNil(current.latest); XCTAssertTrue(past.items.isEmpty)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/briefing", "/v1/conversations/search"])
    }
    func testMemorySettingsSearchIsOwnerOnlyAndUsesTheCoreContract() async throws {
        let connection = FixtureConnection([reply(#"{"items":[],"truncated":false}"#)])
        let owner = NativeCoreClient(connection: connection)
        let result = try await owner.memories(query: "project", category: "goal")
        XCTAssertTrue(result.items.isEmpty)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/memory/search"])
        let body = try XCTUnwrap(calls.first?.body)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(json["query"] as? String, "project")
        XCTAssertEqual(json["settings_page"] as? Bool, true)
        XCTAssertEqual(json["category"] as? String, "goal")

        let pairedConnection = FixtureConnection([])
        let paired = NativeCoreClient(connection: pairedConnection, role: .pairedDevice(allowedSources: ["documents"]))
        do { _ = try await paired.memories(); XCTFail("Paired devices must not read private memory") }
        catch { XCTAssertEqual(error as? NativeCoreError, .permission) }
        let pairedCalls = await pairedConnection.observed()
        XCTAssertTrue(pairedCalls.isEmpty)
    }

    func testMemoryCorrectionAndExpiryUseExactVersionAndExplicitNull() async throws {
        let record = """
        {"memory_id":"memory-12345678","text":"Corrected fact","provenance":{"kind":"owner_correction"},
         "confidence":"confirmed","version":2,"created_at":"2026-01-01T00:00:00Z",
         "updated_at":"2026-01-02T00:00:00Z","expires_at":null,"history":[]}
        """
        let connection = FixtureConnection([reply(record), reply(record)])
        let client = NativeCoreClient(connection: connection)
        _ = try await client.correctMemory("memory-12345678", expectedVersion: 1, text: "Corrected fact")
        _ = try await client.setMemoryExpiry("memory-12345678", expectedVersion: 2, expiresAt: nil)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/memory/correct", "/v1/memory/expiry"])
        let expiryBody = try XCTUnwrap(calls[1].body)
        let expiryJSON = try XCTUnwrap(JSONSerialization.jsonObject(with: expiryBody) as? [String: Any])
        XCTAssertTrue(expiryJSON.keys.contains("expires_at"))
        XCTAssertTrue(expiryJSON["expires_at"] is NSNull)
    }

    func testMemoryDeletionReturnsApprovalGateWithoutAssumingDeletion() async throws {
        let connection = FixtureConnection([reply(#"{"status":"needs_approval","code":"approval_required","approval_id":"0123456789abcdef","category":3}"#)])
        let client = NativeCoreClient(connection: connection)
        let result = try await client.requestMemoryDeletion(["memory-12345678"])
        XCTAssertEqual(result.status, "needs_approval")
        XCTAssertEqual(result.category, 3)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/memory/delete"])
    }

    func testApprovalRecordsDecisionWithoutExecutingAction() async throws {
        let list = """
        {"items":[{"approval_id":"0123456789abcdef","action":"local.review","expires_at":"2099-01-01T12:00:00Z"}],"truncated":false}
        """
        let review = """
        {"action":"local.review","outcome":{"status":"needs_approval","approval_id":"0123456789abcdef",
        "approval_expires_at":"2099-01-01T12:00:00Z","exact_payload":{"note":"Synthetic"}}}
        """
        let connection = FixtureConnection([reply(list), reply(review), reply(review), reply("{\"granted\":true}")])
        let client = NativeCoreClient(connection: connection)
        let pending = try await client.pendingApprovals()
        let current = try await client.review(try XCTUnwrap(pending.items.first))
        XCTAssertTrue(current.responseText.contains("Synthetic"))
        let decision = try await client.decide(current, .approve)
        XCTAssertTrue(decision.granted)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/actions/pending", "/v1/actions/pending/review",
                                           "/v1/actions/pending/review", "/v1/actions/approve"])
    }
    func testChangedReviewMustBeReopenedBeforeDecision() async throws {
        let list = """
        {"items":[{"approval_id":"0123456789abcdef","action":"local.review","expires_at":"2099-01-01T12:00:00Z"}],"truncated":false}
        """
        let review = """
        {"action":"local.review","outcome":{"status":"needs_approval","approval_id":"0123456789abcdef",
        "approval_expires_at":"2099-01-01T12:00:00Z","exact_payload":{"note":"Synthetic"}}}
        """
        let connection = FixtureConnection([reply(list), reply(review), reply(review.replacingOccurrences(of: "Synthetic", with: "Changed"))])
        let client = NativeCoreClient(connection: connection)
        let pending = try await client.pendingApprovals()
        let current = try await client.review(try XCTUnwrap(pending.items.first))
        do { _ = try await client.decide(current, .approve); XCTFail("Expected changed review refusal") }
        catch { XCTAssertEqual(error as? NativeCoreError, .changed) }
        let calls = await connection.observed()
        XCTAssertFalse(calls.contains { $0.path == "/v1/actions/approve" })
    }
}

private let syntheticAnswer = """
{"task_id":"task-12345","answer":"Synthetic result","verification":{"status":"verified","citation_failures":[]},
"citations":[],"coverage":{"state":"complete","searched":1,"total":1,"as_of":"2026-01-01T12:00:00Z"},
"limitations":[],"not_searched":[]}
"""

final class ContinuityTests: XCTestCase {
    func testPairedCreatorAndOwnerReadSameTaskWithoutResubmitting() async throws {
        let queued = taskJSON
        let completed = taskJSON.replacingOccurrences(of: "queued", with: "completed")
        let device = FixtureConnection([reply(queued, status: 201), reply(completed), reply(syntheticAnswer)])
        let owner = FixtureConnection([reply(completed), reply(syntheticAnswer)])
        let paired = NativeCoreClient(connection: device, role: .pairedDevice(allowedSources: ["documents"]))
        let local = NativeCoreClient(connection: owner)
        let created = try await paired.submit(TaskRequest(objective: "Synthetic question", sourceScope: ["documents"],
                                                           idempotencyKey: "request-123", temporary: true))
        let deviceSession = ContinuitySession(core: paired, selection: .owned(taskID: created.taskId, conversationID: created.conversationId))
        let ownerSession = ContinuitySession(core: local, selection: .owned(taskID: created.taskId, conversationID: created.conversationId))
        let deviceView = await deviceSession.resume()
        let ownerView = await ownerSession.resume()
        XCTAssertEqual(deviceView.freshness, .current)
        XCTAssertEqual(ownerView.taskID, deviceView.taskID)
        XCTAssertEqual(ownerView.conversationID, deviceView.conversationID)
        XCTAssertEqual(ownerView.answer?.answer, deviceView.answer?.answer)
        let deviceCalls = await device.observed()
        let ownerCalls = await owner.observed()
        XCTAssertEqual(deviceCalls.filter { $0.method == "POST" && $0.path == "/v1/tasks" }.count, 1)
        XCTAssertTrue(ownerCalls.allSatisfy { $0.method == "GET" })
        await deviceSession.markOffline()
        let offline = await deviceSession.snapshot()
        XCTAssertEqual(offline.freshness, .offline)
        XCTAssertEqual(offline.taskID, created.taskId)
        XCTAssertNil(offline.phase); XCTAssertNil(offline.answer)
    }

    func testReadOnlyHandoffUsesExactTaskRouteAndCannotStop() async throws {
        let list = """
        {"handoffs":[{"task_id":"task-12345","question":"Synthetic question","state":"queued","expires_at":"2099-01-01T12:00:00Z"}],"more":false}
        """
        let completed = "{\"task_id\":\"task-12345\",\"state\":\"completed\",\"answer\":\(syntheticAnswer)}"
        let connection = FixtureConnection([reply(list), reply(completed), reply("{}", status: 404)])
        let client = NativeCoreClient(connection: connection, role: .pairedDevice(allowedSources: ["documents"]))
        let handoffs = try await client.handoffs()
        let item = try XCTUnwrap(handoffs.handoffs.first)
        let session = ContinuitySession(core: client, selection: .readOnlyHandoff(taskID: item.taskId, expiresAt: item.expiresAt))
        let result = await session.resume()
        XCTAssertEqual(result.taskID, item.taskId)
        XCTAssertEqual(result.answer?.answer, "Synthetic result")
        XCTAssertNil(result.conversationID) // this response does not supply one
        do { _ = try await session.requestStop(); XCTFail("Read-only handoff cannot stop task") }
        catch { XCTAssertEqual(error as? NativeCoreError, .permission) }
        let noLongerAvailable = await session.resume()
        XCTAssertEqual(noLongerAvailable.freshness, .unavailable)
        XCTAssertNil(noLongerAvailable.answer); XCTAssertNil(noLongerAvailable.phase)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/handoffs", "/v1/handoffs/read", "/v1/handoffs/read"])
    }

    func testOwnedStopAndResumeUseSameTaskWithoutCreate() async throws {
        let cancelling = taskJSON.replacingOccurrences(of: "false", with: "true")
        let cancelled = cancelling.replacingOccurrences(of: "queued", with: "cancelled")
        let connection = FixtureConnection([reply(cancelling), reply(cancelled)])
        let client = NativeCoreClient(connection: connection, role: .pairedDevice(allowedSources: ["documents"]))
        let session = ContinuitySession(core: client, selection: .owned(taskID: "task-12345", conversationID: "conversation-1"))
        let requested = try await session.requestStop()
        XCTAssertEqual(requested.phase, .queued)
        XCTAssertEqual(requested.cancellationRequested, true)
        let finished = await session.resume()
        XCTAssertEqual(finished.phase, .cancelled)
        XCTAssertEqual(finished.taskID, requested.taskID)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/tasks/task-12345/cancel", "/v1/tasks/task-12345"])
    }

    func testPairedDeviceNeverAssumesOwnerApprovalAccess() async throws {
        let connection = FixtureConnection([])
        let client = NativeCoreClient(connection: connection, role: .pairedDevice(allowedSources: ["documents"]))
        do { _ = try await client.pendingApprovals(); XCTFail("Not an owner route") }
        catch { XCTAssertEqual(error as? NativeCoreError, .permission) }
        let calls = await connection.observed()
        XCTAssertTrue(calls.isEmpty)
    }

    func testOwnerExplicitlySharesAndRevokesExistingTask() async throws {
        let devices = """
        {"devices":[{"device_id":"device-123","label":"Synthetic iPad","paired_at":"2026-01-01T12:00:00Z","revoked_at":null}]}
        """
        let shared = """
        {"task_id":"task-12345","expires_at":"2099-01-01T12:00:00Z"}
        """
        let connection = FixtureConnection([reply(devices), reply(shared), reply("{\"revoked\":true}")])
        let client = NativeCoreClient(connection: connection)
        let list = try await client.devices()
        let picked = try XCTUnwrap(list.devices.first)
        XCTAssertFalse(picked.isRevoked)
        let receipt = try await client.shareHandoff(taskID: "task-12345", deviceID: picked.deviceId)
        XCTAssertEqual(receipt.taskId, "task-12345")
        try await client.revokeHandoff(receipt.taskId)
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/devices", "/v1/handoffs/share", "/v1/handoffs/revoke"])
    }
}

// UC-L16: the Core's cache ruling is read from the sync and revoke replies and decided on this device's clock.
final class DeviceCacheRulingTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)  // 15 Jan 2027, synthetic clock

    private func ruling(_ json: String) throws -> DeviceCacheRuling {
        let decoder = JSONDecoder(); decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(DeviceCacheRuling.self, from: Data(json.utf8))
    }

    func testStorageGivesTheUsedShareAndWhatAtlasHolds() throws {
        let json = #"{"pressure":"ok","free_bytes":250,"total_bytes":1000,"categories":[{"category":"indexes","bytes":30},{"category":"models","bytes":12}],"doing":[],"never":[],"budget_bytes":null,"over_budget":false}"#
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let storage = try decoder.decode(StorageStatus.self, from: Data(json.utf8))
        XCTAssertEqual(storage.usedShare, 0.75, accuracy: 0.0001)
        XCTAssertEqual(storage.atlasBytes, 42)
    }

    func testKeptRulingKeepsOnlyOwnRecordDomainsUntilExpiry() throws {
        let kept = try ruling(#"{"keep":["notes","finance","calendar"],"wipe":false,"reason":"","expires_at":"2027-06-01T00:00:00Z"}"#)
        XCTAssertEqual(kept.outcome(now: now), .keep(["notes", "calendar"]))  // finance is never cached on a device
    }

    func testWipeExpiredAndUnreadableRulingsPurge() throws {
        let revoked = try ruling(#"{"keep":[],"wipe":true,"reason":"revoked","expires_at":null}"#)
        XCTAssertEqual(revoked.outcome(now: now), .purge(reason: "revoked"))
        let expired = try ruling(#"{"keep":["notes"],"wipe":false,"reason":"","expires_at":"2027-01-01T00:00:00Z"}"#)
        XCTAssertEqual(expired.outcome(now: now), .purge(reason: "expired"))
        let unreadable = try ruling(#"{"keep":["notes"],"wipe":false,"reason":"","expires_at":null}"#)
        XCTAssertEqual(unreadable.outcome(now: now), .purge(reason: "unreadable"))
    }

    func testDeviceReadsItsRulingFromSyncAndIsRefusedOnceRevoked() async throws {
        let synced = #"{"results":[],"cache":{"keep":["notes"],"wipe":false,"reason":"","expires_at":"2027-06-01T00:00:00Z"}}"#
        let connection = FixtureConnection([reply(synced), reply("{\"detail\":\"refused\"}", status: 403)])
        let client = NativeCoreClient(connection: connection, role: .pairedDevice(allowedSources: []))
        let read = try await client.deviceCacheRuling()
        XCTAssertEqual(read?.keep, ["notes"])
        do {
            _ = try await client.deviceCacheRuling()
            XCTFail("a revoked device must be refused")
        } catch NativeCoreError.permission {
        }
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/sync", "/v1/sync"])
        XCTAssertEqual(String(decoding: try XCTUnwrap(calls.first?.body), as: UTF8.self), #"{"ops":[]}"#)
    }

    func testOwnerRevokeReturnsTheRulingThatNowApplies() async throws {
        let revoked = #"{"revoked":true,"cache":{"keep":[],"wipe":true,"reason":"revoked","expires_at":null}}"#
        let connection = FixtureConnection([reply(revoked)])
        let client = NativeCoreClient(connection: connection)
        let result = try await client.revokeDevice("device-123")
        XCTAssertEqual(result.cache?.outcome(now: now), .purge(reason: "revoked"))
        let calls = await connection.observed()
        XCTAssertEqual(calls.map(\.path), ["/v1/devices/revoke"])
    }
}

final class TripMapPinTests: XCTestCase {
    func testMapVisualKeepsOnlyItemsWithCoordinates() throws {
        let json = """
        {"status":"ok","page":"travel","summary":{},"insights":[],"visuals":[
          {"kind":"map","title":"Trips","items":[
            {"id":"lisbon","title":"Lisbon","latitude":38.72,"longitude":-9.14,"detail":"Flight in 12 days"},
            {"id":"no-place","title":"Unplaced","detail":"No coordinates"},
            {"id":"bad","title":"Out of range","latitude":120,"longitude":10,"detail":"x"},
            {"id":"text-coords","title":"Kyoto","latitude":"35.01","longitude":"135.76"}
          ]}
        ]}
        """
        let page = try JSONDecoder().decode(PageSurface.self, from: Data(json.utf8))
        let pins = page.visuals[0].mapPins
        XCTAssertEqual(pins.map(\.title), ["Lisbon", "Kyoto"])
        XCTAssertEqual(pins[0].detail, "Flight in 12 days")
        XCTAssertEqual(pins[1].latitude, 35.01, accuracy: 0.0001)
    }
}

final class SharedClientTests: XCTestCase {
    private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(type, from: Data(json.utf8))
    }

    // CHAT-02: the pieces of an answer are added once, in order, and only for this task; an error clears them.
    func testPartialAnswersAreFoldedInOrderAndAnErrorClearsThem() {
        let body = """
        event: partial_answer
        data: {"seq":2,"task_id":"task-1","type":"partial_answer","delta":" world"}

        event: partial_answer
        data: {"seq":1,"task_id":"task-1","type":"partial_answer","delta":"Hello"}

        data: {"seq":3,"task_id":"other-task","type":"partial_answer","delta":" never"}
        data: not json
        """
        let events = parsePartialAnswerEvents(Data(body.utf8), taskID: "task-1")
        var shown = StreamedAnswer()
        shown.apply(events)
        shown.apply(events)
        XCTAssertEqual(shown.text, "Hello world")
        XCTAssertEqual(shown.seq, 2)
        shown.apply(parsePartialAnswerEvents(Data(#"data: {"seq":4,"task_id":"task-1","type":"error"}"#.utf8), taskID: "task-1"))
        XCTAssertEqual(shown.text, "")
        XCTAssertTrue(shown.blocked)
    }

    // AUTO-01: the reply says which model answered and why.
    func testTheModelLineSaysWhichModelAndWhy() throws {
        func line(_ reason: String) throws -> ModelDescriptor {
            try decode(ModelDescriptor.self, #"{"model_id":"m-1","runtime":"mlx","role":"primary","route_reason":"\#(reason)"}"#)
        }
        XCTAssertEqual(try line("deep_model").answeredBy(selection: "auto"), "Answered by m-1, the deeper model")
        XCTAssertEqual(try line("deep_model").answeredBy(selection: "owner"), "Answered by m-1, your choice")
        XCTAssertEqual(try line("memory_fallback").answeredBy(selection: "auto"), "Answered by m-1, because it fits in the free memory")
    }

    // SRC-09: every source once, with the Core's own state and at most one step.
    func testTheSourceListKeepsTheCoresStateAndStep() throws {
        let list = try decode(SourceList.self, """
        {"sources":[{"id":"documents","title":"Documents","status":"connected","detail":"Atlas can read these.","action":null,"explain_next":"Ask Atlas a question about them."},
        {"id":"mail","title":"Gmail","status":"not_connected","detail":"Gmail is allowed but not connected.","action":"connect","explain_next":"Choose Connect Gmail."}]}
        """)
        XCTAssertEqual(list.sources.map(\.id), ["documents", "mail"])
        XCTAssertNil(list.sources[0].action)
        XCTAssertEqual(list.sources[1].setupSentence, "Choose Connect Gmail.")
        XCTAssertTrue(SourceList.notConnected.sources.allSatisfy { $0.status == "not_connected" })
    }

    // TRV-03: a pin carries the trip's date and weather exactly as the Core wrote them.
    func testATripPinCarriesItsDateAndWeather() throws {
        let page = try JSONDecoder().decode(PageSurface.self, from: Data("""
        {"status":"ok","page":"travel","summary":{},"insights":[],"visuals":[{"kind":"map","title":"Trips","items":[
        {"id":"trip-1","title":"Lisbon","latitude":38.72,"longitude":-9.14,"detail":"2027-01-10 \u{00B7} 12.5 C, cloudy"}]}]}
        """.utf8))
        XCTAssertEqual(page.visuals[0].mapPins.first?.detail, "2027-01-10 \u{00B7} 12.5 C, cloudy")
    }
}

 
final class SharedTaskLifecycleLabelTests: XCTestCase {
    func testEveryTaskPhaseHasOneSharedOwnerFacingLabel() {
        let expected: [(TaskPhase, String)] = [
            (.requested, "Received"), (.policyChecked, "Checking access"),
            (.queued, "Waiting"), (.running, "Working"),
            (.retrieved, "Searching sources"), (.drafted, "Preparing an answer"),
            (.verified, "Checking the answer"), (.waitingForOwner, "Waiting for you"),
            (.completed, "Completed"), (.partiallyCompleted, "Completed with limitations"),
            (.failed, "Failed"), (.cancelled, "Cancelled"), (.expired, "Expired")
        ]
        for (phase, label) in expected {
            XCTAssertEqual(phase.lifecycleLabel, label)
        }
    }
}


final class SharedNavigationContractTests: XCTestCase {
    func testEveryNativeDestinationHasStableLabelsAndSymbols() {
        XCTAssertEqual(AtlasDestination.allCases.count, 12)
        XCTAssertEqual(AtlasDestination.home.navigationTitle, "Chat")
        XCTAssertEqual(AtlasDestination.energy.navigationTitle, "Home")
        XCTAssertEqual(AtlasDestination.finance.navigationTitle, "Money")
        XCTAssertEqual(AtlasDestination.settings.navigationTitle, "Me")
        XCTAssertEqual(AtlasDestination.investments.navigationTitle, "Investments")
        XCTAssertEqual(Set(AtlasDestination.allCases.map(\.rawValue)).count, AtlasDestination.allCases.count)
        XCTAssertTrue(AtlasDestination.allCases.allSatisfy { !$0.symbol.isEmpty })
    }
}
