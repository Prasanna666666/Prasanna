import CryptoKit
import XCTest
@testable import AtlasKit

/// A transport that can be switched off, to stand in for a phone with no connection.
final class SwitchableTransport: HTTPTransport {
    var up = true
    let inner: any HTTPTransport
    init(_ inner: any HTTPTransport) { self.inner = inner }
    func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
        guard up else { throw AtlasError.local("unreachable") }
        return try inner.send(method: method, target: target, headers: headers, body: body)
    }
}

final class PairingLogicTests: XCTestCase {
    private let fingerprint = String(repeating: "ab", count: 32)

    func testAnInviteIsReadOnlyIfEveryPartIsWellFormedAndTheAddressIsSafe() {
        let good = PairingInvite(code: "code-12345678", fingerprint: fingerprint, address: "https://mac.example.invalid")
        XCTAssertEqual(PairingInvite.parse(good.text), good)
        XCTAssertNil(PairingInvite.parse("atlas://pair?code=short&fp=\(fingerprint)&addr=https://mac.example.invalid"))
        XCTAssertNil(PairingInvite.parse("atlas://pair?code=code-12345678&fp=nothex&addr=https://mac.example.invalid"))
        XCTAssertNil(PairingInvite.parse("atlas://pair?code=code-12345678&fp=\(fingerprint)&addr=http://api.example.com"), "plain http to the Internet is not an address")
        XCTAssertNotNil(PairingInvite.parse("atlas://pair?code=code-12345678&fp=\(fingerprint)&addr=http://192.168.1.20:8443"))
        XCTAssertNil(PairingInvite.parse("atlas://pair?code=code-12345678&code=code-87654321&fp=\(fingerprint)&addr=https://mac.example.invalid"), "a repeated parameter must be refused, not trap")
        XCTAssertNil(PairingInvite.parse("atlas://pair?code=code-12345678&fp=\(fingerprint)&fp=\(fingerprint)&addr=https://mac.example.invalid&addr=https://other.example.invalid"))
        XCTAssertNil(PairingInvite.parse("https://pair?code=code-12345678"))
        XCTAssertNil(PairingInvite.parse("not an invite"))
    }

    func testTheMacShowsAnInviteOnlyForAnAddressAPhoneWouldAcceptAndOnlyFromARealOffer() {
        let offer: [String: Any] = ["code": "code-12345678", "core_fingerprint": fingerprint, "expires_at": "2026-12-01T10:00:00Z"]
        XCTAssertEqual(PairingInvite.make(offer: offer, address: " https://mac.example.invalid ")?.address, "https://mac.example.invalid")
        XCTAssertNil(PairingInvite.make(offer: offer, address: "http://api.example.com"))
        XCTAssertNil(PairingInvite.make(offer: offer, address: ""))
        XCTAssertNil(PairingInvite.make(offer: ["code": "x"], address: "https://mac.example.invalid"))
    }

    func testTheDeviceAcceptsOnlyTheCoreWhoseKeyMatchesTheFingerprintAndWhoSignedItsKeyAndNonce() {
        let core = Curve25519.Signing.PrivateKey()
        let fp = SHA256.hash(data: core.publicKey.rawRepresentation).map { String(format: "%02x", $0) }.joined()
        let invite = PairingInvite(code: "code-12345678", fingerprint: fp, address: "https://mac.example.invalid")
        let identity = DeviceIdentity.generate()
        let nonce = PairingExchange.nonce()
        func answer(_ signer: Curve25519.Signing.PrivateKey, nonce: String) -> [String: Any] {
            let proof = try! signer.signature(for: identity.signer.publicKey.rawRepresentation + Data(nonce.utf8))
            return ["core_public_key": signer.publicKey.rawRepresentation.base64EncodedString(), "proof": proof.base64EncodedString()]
        }
        XCTAssertTrue(PairingExchange.verifyCore(invite: invite, identity: identity, nonce: nonce, response: answer(core, nonce: nonce)))
        XCTAssertFalse(PairingExchange.verifyCore(invite: invite, identity: identity, nonce: nonce, response: answer(Curve25519.Signing.PrivateKey(), nonce: nonce)), "an impostor's key does not match the pinned fingerprint")
        XCTAssertFalse(PairingExchange.verifyCore(invite: invite, identity: identity, nonce: nonce, response: answer(core, nonce: "another-nonce")), "a proof for another pairing is refused")
        XCTAssertFalse(PairingExchange.verifyCore(invite: invite, identity: identity, nonce: nonce, response: [:]))
    }

    func testTheQueueKeepsOnlyOwnRecordChangesInOrderAndSurvivesARestart() {
        let blob = MemoryBlob()
        let queue = OfflineQueue(store: blob)
        XCTAssertNil(queue.enqueue("finance.create", payload: [:]), "Finance is not in the vocabulary")
        XCTAssertNil(queue.enqueue("actions.approve", payload: [:]), "an approval can never be queued")
        var draft = RecordDraft(domain: .notes)
        draft.title = "Passport"; draft.text = "Renew it."
        let first = queue.enqueue(create: draft)
        let second = queue.enqueue(OwnDomain.notes.archiveAction, payload: ["id": "n1", "expected_version": 1])
        XCTAssertEqual(queue.operations.map { $0.opID }, [first!.opID, second!.opID])
        XCTAssertEqual(OfflineQueue(store: blob).operations, queue.operations)  // a restart keeps them
        XCTAssertTrue(first!.opID.range(of: "^[A-Za-z0-9_-]{8,64}$", options: .regularExpression) != nil)
    }

    func testSyncAnswersAreReadInPlainWordsAndARevokedPhoneIsRecognised() {
        let mixed: [String: Any] = ["results": [["op_id": "a", "status": "applied"], ["op_id": "b", "status": "duplicate"], ["op_id": "c", "status": "conflict", "current_version": 3], ["op_id": "d", "status": "rejected", "code": "operation_not_allowed"]]]
        XCTAssertEqual(SyncResults.interpret(mixed), .synced(applied: 1, duplicates: 1, conflicts: [SyncConflict(opID: "c", currentVersion: 3)], rejected: 1))
        XCTAssertEqual(SyncResults.answered(mixed), ["a", "b", "c", "d"])
        XCTAssertTrue(SyncOutcome.synced(applied: 1, duplicates: 0, conflicts: [SyncConflict(opID: "c", currentVersion: 3)], rejected: 0).message.contains("Nothing was overwritten"))
        XCTAssertFalse(SyncResults.isRevoked(mixed))
        XCTAssertTrue(SyncResults.isRevoked(["results": [["op_id": "a", "status": "rejected", "code": "device_not_allowed"]]]))
        XCTAssertTrue(SyncOutcome.offline.message.contains("saved"))
    }

    func testTheCacheExpiresAfterAWeek() {
        let cached = CachedRecords(fetchedAt: Date(timeIntervalSince1970: 0), rows: [])
        XCTAssertFalse(cached.isExpired(now: Date(timeIntervalSince1970: 6 * 24 * 3600)))
        XCTAssertTrue(cached.isExpired(now: Date(timeIntervalSince1970: 8 * 24 * 3600)))
    }
}

/// The phone engine against the real Core: pairing with a pinned key, reading, working offline, syncing, a conflict, and revocation. Needs `ATLAS_CI_PYTHON` (set by the CI `macos` job).
final class PhoneEngineEndToEndTests: XCTestCase {
    func testAPhonePairsReadsOfflineSyncsHandlesAConflictAndIsWipedWhenRevoked() throws {
        try exercisePhoneLifecycle(overRelay: false)
    }

    func testAPhoneSyncsOfflineChangesAndHandlesConflictsThroughTheRelay() throws {
        try exercisePhoneLifecycle(overRelay: true)
    }

    private func exercisePhoneLifecycle(overRelay: Bool) throws {
        let environment = ProcessInfo.processInfo.environment
        if environment["CI"] != nil { XCTAssertNotNil(environment["ATLAS_CI_PYTHON"], "on CI this test must run, not be skipped") }
        guard let python = environment["ATLAS_CI_PYTHON"] else { throw XCTSkip("ATLAS_CI_PYTHON is not set") }
        let base = URL(fileURLWithPath: "/tmp/atl" + UUID().uuidString.prefix(8).lowercased())
        let socket = base.appendingPathComponent("run/core.sock").path
        try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        try CoreTestKeychain.verifyEmpty(python: python)
        let launcher = CoreLauncher(executable: URL(fileURLWithPath: python), arguments: ["-m", "atlas_core.serve"])
        defer { launcher.stop(); CoreTestKeychain.clean(python: python); try? FileManager.default.removeItem(at: base) }
        try launcher.start(dataDir: base.appendingPathComponent("core").path, socket: socket)

        let owner = CoreClient(socketPath: socket, signer: Curve25519.Signing.PrivateKey(), clientID: "owner-phone-ci-0001")
        try owner.enrolSelf(bootstrapCode: try XCTUnwrap(launcher.bootstrapCode))
        _ = try owner.act("notes.create", payload: ["id": "note-passport", "date": "2026-10-18T00:00:00Z", "title": "Passport", "fields": ["text": "Renew it."]])

        let relay = Process()
        defer { if relay.isRunning { relay.terminate(); relay.waitUntilExit() } }
        let address: String
        let link: SwitchableTransport
        if overRelay {
            address = try startRelay(relay, python: python, socket: socket, directory: base)
            link = SwitchableTransport(try XCTUnwrap(RemoteHTTP(address: address)))
        } else {
            address = "https://mac.example.invalid"
            link = SwitchableTransport(UnixHTTP(path: socket))
        }
        let vault = MemoryVault()
        let queue = MemoryBlob()
        var caches: [OwnDomain: MemoryBlob] = [:]
        let phone = PhoneEngine(vault: vault, queueStore: queue, cacheFor: { domain in caches[domain] ?? { let b = MemoryBlob(); caches[domain] = b; return b }() }, transportFor: { _ in link })
        XCTAssertEqual(phone.link, .notPaired)

        // pairing: a stranger's code, a stolen-looking invite and an impostor's fingerprint all fail; the real one works
        let offer = try owner.openPairingOffer()
        let code = try XCTUnwrap(offer["code"] as? String), fingerprint = try XCTUnwrap(offer["core_fingerprint"] as? String)
        XCTAssertEqual(phone.pair(inviteText: "nonsense", label: "My phone"), .failed(PairingOutcome.badInvite))
        let wrong = PairingInvite(code: "wrong-code-1234", fingerprint: fingerprint, address: address).text
        XCTAssertEqual(phone.pair(inviteText: wrong, label: "My phone"), .failed(PairingOutcome.message(forCoreCode: "forbidden")))
        XCTAssertFalse(phone.isPaired)
        let impostor = PairingInvite(code: code, fingerprint: String(repeating: "0", count: 64), address: address).text
        XCTAssertEqual(phone.pair(inviteText: impostor, label: "My phone"), .failed(PairingOutcome.impostor))
        XCTAssertFalse(phone.isPaired, "nothing is kept when the Core could not prove itself")
        let second = try owner.openPairingOffer()
        let invite = PairingInvite(code: try XCTUnwrap(second["code"] as? String), fingerprint: fingerprint, address: address).text
        guard case .paired(let device) = phone.pair(inviteText: invite, label: "My phone") else { return XCTFail("pairing should work") }
        XCTAssertTrue(phone.isPaired)
        XCTAssertEqual(phone.link, .online)
        XCTAssertTrue((try owner.devices()).contains { ($0["device_id"] as? String) == device.id })

        // reading, online and then offline from the cache
        let online = phone.records(.notes)
        guard case .loaded(let rows) = online.state else { return XCTFail("expected the note") }
        XCTAssertEqual(rows.map { $0.title }, ["Passport"])
        XCTAssertFalse(online.fromCache)
        link.up = false
        let offline = phone.records(.notes)
        XCTAssertTrue(offline.fromCache)
        guard case .partial(let cachedRows, let note) = offline.state else { return XCTFail("expected the cached note") }
        XCTAssertEqual(cachedRows.map { $0.title }, ["Passport"])
        XCTAssertTrue(note.contains("Saved on this phone"))
        XCTAssertEqual(phone.link, .offline)
        XCTAssertEqual({ if case .unavailable = phone.records(.travel).state { return true } else { return false } }(), true, "nothing was cached for Travel, and it says so")

        // adding offline keeps the change, then it goes through when the Mac is back
        var draft = RecordDraft(domain: .notes)
        draft.title = "Offline idea"; draft.text = "Written on a train."
        XCTAssertEqual(phone.add(draft), .offline)
        XCTAssertEqual(phone.pendingChanges, 1)
        link.up = true
        XCTAssertEqual(phone.sync(), .synced(applied: 1, duplicates: 0, conflicts: [], rejected: 0))
        XCTAssertEqual(phone.pendingChanges, 0)
        XCTAssertEqual(phone.sync(), .nothingToSend)
        guard case .loaded(let ownerRows) = RecordsOutcome.from(try owner.records("notes")) else { return XCTFail() }
        XCTAssertEqual(Set(ownerRows.map { $0.title }), ["Passport", "Offline idea"])

        // a conflict: the Mac changed the note after the phone last read it, so archiving the old version is reported, not applied
        _ = phone.records(.notes)
        let stale = try XCTUnwrap({ () -> OwnRecord? in if case .loaded(let r) = phone.records(.notes).state { return r.first { $0.title == "Passport" } } else { return nil } }())
        _ = try owner.act("notes.edit", payload: ["id": stale.id, "expected_version": stale.version, "fields": ["text": "Renewed."]])
        guard case .synced(let applied, _, let conflicts, _) = phone.archive(stale, in: .notes) else { return XCTFail("expected a sync result") }
        XCTAssertEqual(applied, 0)
        XCTAssertEqual(conflicts.count, 1)
        XCTAssertNotNil(conflicts.first?.currentVersion)
        guard case .loaded(let after) = RecordsOutcome.from(try owner.records("notes")) else { return XCTFail() }
        XCTAssertTrue(after.contains { $0.title == "Passport" }, "the conflicting archive did not overwrite anything")

        // Revocation wipes unsent work as well as cached records at the next contact.
        link.up = false
        draft.title = "Never sent"
        XCTAssertEqual(phone.add(draft), .offline)
        XCTAssertEqual(phone.pendingChanges, 1)
        XCTAssertTrue(try owner.revokeDevice(device.id))
        link.up = true
        _ = phone.records(.notes)
        XCTAssertEqual(phone.link, .revoked)
        XCTAssertFalse(phone.isPaired)
        XCTAssertNil(caches[.notes]?.load(), "the cache is erased when the pairing ends")
        XCTAssertEqual(phone.pendingChanges, 0)
        XCTAssertTrue(OfflineQueue(store: queue).operations.isEmpty)
        guard case .loaded(let finalRows) = RecordsOutcome.from(try owner.records("notes")) else { return XCTFail() }
        XCTAssertFalse(finalRows.contains { $0.title == "Never sent" })
    }

    private func startRelay(_ relay: Process, python: String, socket: String, directory: URL) throws -> String {
        let portFile = directory.appendingPathComponent("relay-port")
        relay.executableURL = URL(fileURLWithPath: python)
        relay.arguments = ["-c", """
            import sys
            from pathlib import Path
            from atlas_core.relay import Relay

            port_file = Path(sys.argv[2])
            with Relay("127.0.0.1", 0, Path(sys.argv[1])) as relay:
                pending = port_file.with_suffix(".pending")
                pending.write_text(str(relay.server_address[1]), encoding="ascii")
                pending.replace(port_file)
                relay.serve_forever()
            """, socket, portFile.path]
        try relay.run()
        let deadline = Date().addingTimeInterval(10)
        while relay.isRunning && Date() < deadline {
            if let value = try? String(contentsOf: portFile, encoding: .ascii), let port = UInt16(value), port > 0 {
                return "http://127.0.0.1:\(port)"
            }
            Thread.sleep(forTimeInterval: 0.05)
        }
        throw AtlasError.local("The loopback relay did not start.")
    }
}

/// A transport that answers from a script: no Core, no socket.
final class ScriptedTransport: HTTPTransport {
    var answers: [String: (Int, String)] = [:]
    func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
        let (status, text) = answers[target] ?? (404, #"{"code":"not_found","message":"x","retryable":false}"#)
        return UnixHTTP.Response(status: status, headers: ["x-atlas-api-version": "1.1"], body: Data(text.utf8))  // a 1.1 Core echoes the version on every response, errors included; the client refuses a response without it
    }
}

/// ATLAS-IOS-052: only a Core that still refuses this phone's own signature on a request that asks for nothing counts as a revocation; any other refusal leaves the queue and the saved records alone.
final class RevocationConfirmationTests: XCTestCase {
    private func pairedPhone(_ transport: ScriptedTransport) -> (PhoneEngine, MemoryBlob) {
        let identity = DeviceIdentity.generate()
        let vault = MemoryVault()
        try? vault.save(PairedDevice(id: identity.id, keyBytes: identity.signer.rawRepresentation, fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid"))
        let queue = MemoryBlob()
        queue.save(Data("[]".utf8))
        return (PhoneEngine(vault: vault, queueStore: queue, cacheFor: { _ in MemoryBlob() }, transportFor: { _ in transport }), queue)
    }

    private let forbidden = #"{"code":"forbidden","message":"x","retryable":false}"#
    private let unauthenticated = #"{"code":"unauthenticated","message":"x","retryable":false}"#

    func testPhoneStatusMustBelongToTheExactTaskBeingReopened() throws {
        let transport = ScriptedTransport()
        let path = "/v1/tasks/original-task"
        let (phone, _) = pairedPhone(transport)
        let client = try XCTUnwrap(phone.taskClient())
        transport.answers[path] = (200, #"{"task_id":"another-task","state":"completed"}"#)
        XCTAssertThrowsError(try client.phoneTaskStatus("original-task"))
        transport.answers[path] = (200, #"{"state":"completed"}"#)
        XCTAssertThrowsError(try client.phoneTaskStatus("original-task"))
        transport.answers[path] = (200, #"{"task_id":"original-task","state":"completed"}"#)
        XCTAssertEqual(try client.phoneTaskStatus("original-task").phase, .completed)
    }

    func testARefusalOfOneRequestDoesNotEraseThePhoneWhenThePhoneIsStillRecognised() {
        let transport = ScriptedTransport()
        transport.answers["/v1/records/notes"] = (403, forbidden)
        transport.answers["/v1/index/status"] = (200, #"{"state":"idle","indexed":0,"total":0,"newest_indexed":null,"failed":[]}"#)  // an IndexStatus: what the probe route really answers
        let (phone, _) = pairedPhone(transport)
        _ = phone.records(.notes)
        XCTAssertTrue(phone.isPaired, "a refusal that is not a revocation must not erase the pairing")
        XCTAssertNotEqual(phone.link, .revoked)
    }

    func testAStaleClockIsNotARevocation() {
        let transport = ScriptedTransport()
        transport.answers["/v1/records/notes"] = (401, unauthenticated)
        transport.answers["/v1/index/status"] = (401, unauthenticated)
        let (phone, _) = pairedPhone(transport)
        _ = phone.records(.notes)
        XCTAssertTrue(phone.isPaired)
    }

    func testARevokedPhoneIsErasedOnlyWhenTheCoreRefusesItsSignatureOnAnEmptyRequestToo() {
        let transport = ScriptedTransport()
        transport.answers["/v1/records/notes"] = (403, forbidden)
        transport.answers["/v1/index/status"] = (403, forbidden)
        let (phone, _) = pairedPhone(transport)
        _ = phone.records(.notes)
        XCTAssertFalse(phone.isPaired)
        XCTAssertEqual(phone.link, .revoked)
    }
}

/// ATLAS-IOS-051 / ATLAS-IOS-061: nothing is reported saved unless it was; unreadable stored work is never overwritten; one request always fits the Core's body cap.
final class OfflineQueueDurabilityTests: XCTestCase {
    final class FailingBlob: BlobStore {
        var stored: Data?
        var failing = false
        func load() -> Data? { stored }
        func save(_ data: Data) -> Bool { if failing { return false }; stored = data; return true }
        func erase() { stored = nil }
    }

    final class ProtectedBlob: BlobStore {
        var stored: Data?
        var readable = true
        var canErase = true
        func load() -> Data? { readable ? stored : nil }
        func save(_ data: Data) -> Bool { stored = data; return true }
        func erase() { if canErase { stored = nil } }
        func confirmedAbsent() -> Bool { stored == nil }
    }

    func testPhoneReportsTheDifferenceBetweenAFailedSaveAndAnOfflineQueuedSave() throws {
        let identity = DeviceIdentity.generate()
        let vault = MemoryVault()
        try vault.save(PairedDevice(id: identity.id, keyBytes: identity.signer.rawRepresentation, fingerprint: String(repeating: "a", count: 64), address: "https://mac.example.invalid"))
        let blob = FailingBlob()
        let phone = PhoneEngine(vault: vault, queueStore: blob, cacheFor: { _ in MemoryBlob() }, transportFor: { _ in nil })
        var draft = RecordDraft(domain: .notes)
        draft.title = "Fixture"
        draft.text = "A deliberately offline record"
        blob.failing = true
        XCTAssertFalse(phone.addWithReceipt(draft).stored)
        XCTAssertEqual(OfflineQueue(store: blob).operations.count, 0)
        blob.failing = false
        let receipt = phone.addWithReceipt(draft)
        XCTAssertTrue(receipt.stored)
        XCTAssertEqual(receipt.outcome, .offline)
        XCTAssertEqual(OfflineQueue(store: blob).operations.count, 1)
    }

    func testLockedQueueIsNotEmptyAndCanRecoverAfterUnlockWithoutLosingAnEdit() {
        let blob = ProtectedBlob()
        let old = OfflineQueue(store: blob)
        let retained = old.enqueue("notes.create", payload: note("original"))
        XCTAssertNotNil(retained)
        blob.readable = false
        let openedWhileLocked = OfflineQueue(store: blob)
        XCTAssertTrue(openedWhileLocked.damaged)
        XCTAssertNil(openedWhileLocked.enqueue("notes.create", payload: note("must not overwrite")))
        blob.readable = true
        openedWhileLocked.protectedDataMayBeAvailable()
        XCTAssertFalse(openedWhileLocked.damaged)
        XCTAssertEqual(openedWhileLocked.operations, retained.map { [$0] } ?? [])
    }

    func testFailedEraseOfUnreadableStorageIsNotConfirmedOrLoadedAfterUnlock() {
        let blob = ProtectedBlob()
        let original = OfflineQueue(store: blob)
        XCTAssertNotNil(original.enqueue("notes.create", payload: note("retained until safe erase")))
        blob.readable = false
        blob.canErase = false
        let locked = OfflineQueue(store: blob)
        locked.clear()
        XCTAssertTrue(locked.damaged)
        blob.readable = true
        locked.protectedDataMayBeAvailable()
        XCTAssertTrue(locked.damaged)
        XCTAssertTrue(locked.operations.isEmpty)
        XCTAssertFalse(blob.confirmedAbsent())
    }

    private func note(_ text: String) -> [String: Any] { ["id": "note-" + UUID().uuidString.prefix(8).lowercased(), "date": "2026-10-18T00:00:00Z", "title": "T", "fields": ["text": text]] }

    func testAnEditThatCouldNotBeStoredIsNotReportedSavedAndIsNotKept() {
        let blob = FailingBlob()
        let queue = OfflineQueue(store: blob)
        XCTAssertNotNil(queue.enqueue("notes.create", payload: note("one")))
        blob.failing = true
        XCTAssertNil(queue.enqueue("notes.create", payload: note("two")), "a write that failed is not a saved change")
        XCTAssertEqual(queue.operations.count, 1)
    }

    func testAnUnreadableStoredQueueIsKeptAndNewWorkIsRefusedInsteadOfOverwritingIt() {
        let blob = FailingBlob()
        blob.stored = Data("not json at all".utf8)
        let queue = OfflineQueue(store: blob)
        XCTAssertTrue(queue.damaged)
        XCTAssertNil(queue.enqueue("notes.create", payload: note("new")))
        XCTAssertEqual(blob.stored, Data("not json at all".utf8), "the damaged bytes stay where they are")
    }

    func testAQueueLargerThanOneRequestIsSentInBatchesThatEachFitTheCap() throws {
        let queue = OfflineQueue(store: MemoryBlob())
        for _ in 0..<12 { XCTAssertNotNil(queue.enqueue("notes.create", payload: note(String(repeating: "x", count: 9_000)))) }
        XCTAssertNil(queue.enqueue("notes.create", payload: note(String(repeating: "x", count: 20_000))), "one operation larger than the limit is refused when it is made")
        var batches = 0
        while !queue.operations.isEmpty {
            let batch = queue.nextBatch()
            XCTAssertFalse(batch.isEmpty)
            let body = try JSONSerialization.data(withJSONObject: ["ops": OfflineQueue.requestOps(of: batch)])
            XCTAssertLessThan(body.count, 64 * 1024, "every request fits the Core's body cap")
            queue.remove(Set(batch.map { $0.opID }))
            batches += 1
        }
        XCTAssertGreaterThan(batches, 1)
    }
}

extension RevocationConfirmationTests {
    func testPhoneSyncAcceptsOnlyOneRecognisedReceiptForEveryActuallySentEdit() {
        let batch = [
            QueuedOperation(opID: "sent-edit", name: "notes.edit", payload: Data("{}".utf8)),
            QueuedOperation(opID: "sent-next", name: "notes.edit", payload: Data("{}".utf8))
        ]
        let first = ["op_id": "sent-edit", "status": "applied"]
        let second = ["op_id": "sent-next", "status": "duplicate"]
        XCTAssertTrue(SyncResults.confirms(["results": [second, first]], batch: batch))
        XCTAssertFalse(SyncResults.confirms(["results": [first]], batch: batch))
        XCTAssertFalse(SyncResults.confirms(["results": [first, first]], batch: batch))
        XCTAssertFalse(SyncResults.confirms(["results": [first, ["op_id": "not-yet-sent", "status": "applied"]]], batch: batch))
        XCTAssertFalse(SyncResults.confirms(["results": [first, ["op_id": "sent-next", "status": "unknown"]]], batch: batch))
    }
}

extension RevocationConfirmationTests {
    func testConflictKeepsTheOriginalLocalPayloadAcrossQueueRestartUntilExplicitDiscard() throws {
        let blob = MemoryBlob()
        let queue = OfflineQueue(store: blob)
        let op = try XCTUnwrap(queue.enqueue("notes.edit", payload: ["id": "note-1", "fields": ["text": "Offline text"]]))
        let response = ["results": [["op_id": op.opID, "status": "conflict"]]]
        let review = SyncResults.review(response, batch: [op])
        XCTAssertTrue(queue.remove([op.opID], keeping: review))
        XCTAssertTrue(queue.operations.isEmpty)
        let reopened = OfflineQueue(store: blob)
        let saved = try XCTUnwrap(reopened.needsReview.first)
        XCTAssertEqual(saved.id, op.opID)
        XCTAssertTrue(saved.conflict)
        XCTAssertTrue(saved.detail.contains("Offline text"))
        XCTAssertTrue(reopened.discardReviewed(saved.id))
        XCTAssertTrue(OfflineQueue(store: blob).needsReview.isEmpty)
    }
}
