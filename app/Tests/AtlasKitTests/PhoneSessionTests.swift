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
