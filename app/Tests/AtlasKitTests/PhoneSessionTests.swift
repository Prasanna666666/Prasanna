import XCTest
@testable import AtlasKit

final class PhoneSessionTests: XCTestCase {
    private final class DelayedRecords: HTTPTransport {
        let started: XCTestExpectation
        let release = DispatchSemaphore(value: 0)

        init(started: XCTestExpectation) { self.started = started }

        func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
            XCTAssertEqual(target, "/v1/records/notes")
            started.fulfill()
            guard release.wait(timeout: .now() + 10) == .success else { throw AtlasError.local("test did not release the read") }
            let json = #"{"records":[{"id":"note-1","title":"Private note","date":"2026-10-18T00:00:00Z","version":1,"fields":{"text":"Synthetic content"}}]}"#
            return UnixHTTP.Response(status: 200, headers: ["x-atlas-api-version": "1.1"], body: Data(json.utf8))
        }
    }

    @MainActor
    func testUnpairDiscardsALateReadingAndErasesAllStoredData() async throws {
        let started = expectation(description: "the records request reached the transport")
        let transport = DelayedRecords(started: started)
        let vault = MemoryVault()
        let identity = DeviceIdentity.generate()
        try vault.save(PairedDevice(id: identity.id, keyBytes: identity.signer.rawRepresentation, fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid"))
        let queue = MemoryBlob()
        XCTAssertNotNil(OfflineQueue(store: queue).enqueue("notes.archive", payload: ["id": "note-1", "expected_version": 1]))
        let caches = Dictionary(uniqueKeysWithValues: OwnDomain.allCases.map { ($0, MemoryBlob()) })
        for cache in caches.values { cache.save(Data("previous cache".utf8)) }
        let session = PhoneSession(engine: PhoneEngine(vault: vault, queueStore: queue, cacheFor: { caches[$0]! }, transportFor: { _ in transport }))
        let reading = Task { await session.perform { $0.records(.notes) } }
        await fulfillment(of: [started], timeout: 5)

        let queued = expectation(description: "an edit was queued behind the blocked read")
        let waitingEdit = Task {
            queued.fulfill()
            return await session.perform { _ in XCTFail("queued work started after unpairing was requested") }
        }
        await fulfillment(of: [queued], timeout: 5)

        let unpair = Task { await session.unpair() }
        let deadline = Date().addingTimeInterval(5)
        while !session.isUnpairing && Date() < deadline { await Task.yield() }
        XCTAssertTrue(session.isUnpairing)
        let newWork = await session.perform { _ in XCTFail("new work started while unpairing") }
        XCTAssertNil(newWork)
        transport.release.signal()

        let discarded = await reading.value
        let cancelledEdit = await waitingEdit.value
        let erased = await unpair.value
        XCTAssertNil(discarded, "a read that completed during unpair must not reach the screen")
        XCTAssertNil(cancelledEdit)
        XCTAssertEqual(erased?.link, .notPaired)
        XCTAssertEqual(erased?.pending, 0)
        XCTAssertNil(vault.load())
        XCTAssertNil(queue.load())
        for cache in caches.values { XCTAssertNil(cache.load()) }
    }
}

extension PhoneSessionTests {
    private final class AnswerTransport: HTTPTransport {
        var revoked = false
        var online = true
        var paths: [String] = []

        func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
            paths.append(target)
            guard online else { throw AtlasError.local("offline") }
            let json = revoked ? #"{"code":"forbidden"}"# : #"{"task_id":"task-id-001","answer":"Fixture"}"#
            return UnixHTTP.Response(status: revoked ? 403 : 200, headers: ["x-atlas-api-version": "1.1"], body: Data(json.utf8))
        }
    }

    func testAnswerAuthorizationIsRecheckedAndOfflineIsNotRevocation() throws {
        let wire = AnswerTransport()
        let vault = MemoryVault()
        let identity = DeviceIdentity.generate()
        try vault.save(PairedDevice(id: identity.id, keyBytes: identity.signer.rawRepresentation, fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid"))
        let engine = PhoneEngine(vault: vault, queueStore: MemoryBlob(), cacheFor: { _ in MemoryBlob() }, transportFor: { _ in wire })
        XCTAssertEqual(try engine.readTaskAnswer("task-id-001").get()["answer"] as? String, "Fixture")
        XCTAssertThrowsError(try engine.readTaskAnswer("different-task").get())
        XCTAssertTrue(engine.isPaired)
        wire.online = false
        XCTAssertThrowsError(try engine.readTaskAnswer("task-id-001").get())
        XCTAssertTrue(engine.isPaired)
        wire.online = true
        wire.revoked = true
        XCTAssertThrowsError(try engine.readTaskAnswer("task-id-001").get())
        XCTAssertEqual(Array(wire.paths.suffix(2)), ["/v1/tasks/task-id-001/answer", "/v1/index/status"])
        XCTAssertEqual(engine.link, .revoked)
        XCTAssertFalse(engine.isPaired)
    }

    func testForegroundProbeWipesOnlyAfterConfirmedRevocationAndNeverWhenOffline() throws {
        let wire = AnswerTransport(), vault = MemoryVault(), queue = MemoryBlob()
        let identity = DeviceIdentity.generate()
        try vault.save(PairedDevice(id: identity.id, keyBytes: identity.signer.rawRepresentation, fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid"))
        _ = OfflineQueue(store: queue).enqueue("notes.archive", payload: ["id": "test-note", "expected_version": 1])
        let engine = PhoneEngine(vault: vault, queueStore: queue, cacheFor: { _ in MemoryBlob() }, transportFor: { _ in wire })
        XCTAssertEqual(engine.refreshPairingAuthorization(), .online)
        wire.online = false
        XCTAssertEqual(engine.refreshPairingAuthorization(), .offline)
        XCTAssertTrue(engine.isPaired)
        XCTAssertEqual(engine.pendingChanges, 1)
        wire.online = true
        wire.revoked = true
        XCTAssertEqual(engine.refreshPairingAuthorization(), .revoked)
        XCTAssertEqual(engine.pendingChanges, 0)
        XCTAssertNil(vault.load())
        XCTAssertNil(queue.load())
    }

}

extension PhoneSessionTests {
    func testUnconfirmedRemovalStopsUsingTheOldIdentityAndDoesNotPermitANewPairing() throws {
        final class ResistantVault: DeviceVault {
            var device: PairedDevice?
            func load() -> PairedDevice? { device }
            func save(_ device: PairedDevice) throws { self.device = device }
            func erase() -> Bool { false }
        }
        let identity = DeviceIdentity.generate(), vault = ResistantVault()
        try vault.save(PairedDevice(id: identity.id, keyBytes: identity.signer.rawRepresentation,
                                    fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid"))
        let engine = PhoneEngine(vault: vault, queueStore: MemoryBlob(), cacheFor: { _ in MemoryBlob() }, transportFor: { _ in
            XCTFail("Neither cleanup nor a failed re-pair may contact the old Mac")
            return nil
        })
        XCTAssertTrue(engine.isPaired)
        engine.unpair()
        XCTAssertFalse(engine.isPaired)
        XCTAssertFalse(engine.cleanupConfirmed)
        XCTAssertNil(engine.taskClient())
        guard case .failed = engine.pair(inviteText: "not a code", label: "Phone")
        else { return XCTFail("Unconfirmed cleanup must block pairing") }
        XCTAssertFalse(engine.isPaired)
    }
}

extension PhoneSessionTests {
    private final class RecordsTransport: HTTPTransport {
        enum Mode { case online, offline, sourceDenied, unverifiable }
        var mode: Mode = .online

        func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
            let code: Int, json: String
            switch mode {
            case .online:
                code = 200
                json = #"{"offset":0,"total":1,"records":[{"id":"note-1","title":"Private synthetic record","date":"2026-12-18T00:00:00Z","version":1}]}"#
            case .offline: throw AtlasError.local("unreachable")
            case .sourceDenied: code = 403; json = #"{"code":"source_denied"}"#
            case .unverifiable: throw AtlasError.local("reply_unverified")
            }
            return UnixHTTP.Response(status: code, headers: ["x-atlas-api-version": "1.1"], body: Data(json.utf8))
        }
    }

    func testAnExplicitSourceRefusalOrUnverifiableReplyCannotReopenAnEarlierCache() throws {
        for denial in [RecordsTransport.Mode.sourceDenied, .unverifiable] {
            let wire = RecordsTransport(), vault = MemoryVault(), blob = MemoryBlob()
            let identity = DeviceIdentity.generate()
            try vault.save(PairedDevice(id: identity.id, keyBytes: identity.signer.rawRepresentation,
                                        fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid"))
            let engine = PhoneEngine(vault: vault, queueStore: MemoryBlob(), cacheFor: { _ in blob }, transportFor: { _ in wire })
            XCTAssertFalse(engine.records(.notes).fromCache)
            XCTAssertNotNil(blob.load())
            wire.mode = .offline
            XCTAssertTrue(engine.records(.notes).fromCache)
            wire.mode = denial
            XCTAssertFalse(engine.records(.notes).fromCache)
            XCTAssertTrue(engine.isPaired, "one denied source does not revoke the phone")
            XCTAssertNil(blob.load())
            wire.mode = .offline
            XCTAssertFalse(engine.records(.notes).fromCache)
            wire.mode = .online
            XCTAssertFalse(engine.records(.notes).fromCache)
            wire.mode = .offline
            XCTAssertTrue(engine.records(.notes).fromCache, "only a new valid online reading can reopen the cache")
        }
    }

    func testOfflineCacheFromAnOlderPairingIsWithheldAndRemoved() throws {
        let wire = RecordsTransport(), vault = MemoryVault(), blob = MemoryBlob()
        let old = DeviceIdentity.generate(), new = DeviceIdentity.generate()
        let first = PairedDevice(id: old.id, keyBytes: old.signer.rawRepresentation, fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid")
        let replacement = PairedDevice(id: new.id, keyBytes: new.signer.rawRepresentation, fingerprint: first.fingerprint, address: first.address)
        try vault.save(first)
        let engine = PhoneEngine(vault: vault, queueStore: MemoryBlob(), cacheFor: { _ in blob }, transportFor: { _ in wire })
        XCTAssertFalse(engine.records(.notes).fromCache)
        XCTAssertNotNil(blob.load())
        try vault.save(replacement)
        wire.mode = .offline
        XCTAssertFalse(engine.records(.notes).fromCache)
        XCTAssertNil(blob.load())
    }


    func testForegroundProbeOffersOnlyARealOfflineCacheAndNeverAnUnverifiedReply() throws {
        let wire = RecordsTransport(), vault = MemoryVault(), blob = MemoryBlob()
        let identity = DeviceIdentity.generate()
        try vault.save(PairedDevice(id: identity.id, keyBytes: identity.signer.rawRepresentation, fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid"))
        let engine = PhoneEngine(vault: vault, queueStore: MemoryBlob(), cacheFor: { _ in blob }, transportFor: { _ in wire })
        XCTAssertFalse(engine.records(.notes).fromCache)
        wire.mode = .offline
        XCTAssertEqual(engine.refreshPairingAuthorization(), .offline)
        XCTAssertTrue(engine.cachedRecordsAfterConnectionCheck(.notes).fromCache)
        wire.mode = .unverifiable
        XCTAssertEqual(engine.refreshPairingAuthorization(), .offline)
        XCTAssertFalse(engine.cachedRecordsAfterConnectionCheck(.notes).fromCache)
        XCTAssertNil(blob.load())
    }

}
