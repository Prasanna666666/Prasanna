import Foundation

/// Everything the phone app does that is not drawing: it holds the pairing, reads the owner's own records (from the Mac when it can, from a short-lived cache when it cannot), queues edits offline, syncs them,
/// and asks questions. The screens only show what this reports. A revoked or unpaired phone wipes its cache and queue and says so.
public final class PhoneEngine {
    public enum Link: Equatable { case notPaired, online, offline, revoked }

    private let vault: DeviceVault
    private let queue: OfflineQueue
    private let cacheFor: (OwnDomain) -> BlobStore
    private let transportFor: (String) -> (any HTTPTransport)?
    private let clock: () -> Date
    private let authenticateReplies: Bool
    private var withheldCaches: Set<OwnDomain> = []
    public private(set) var link: Link
    public private(set) var cleanupConfirmed = true

    public init(vault: DeviceVault, queueStore: BlobStore, cacheFor: @escaping (OwnDomain) -> BlobStore, transportFor: @escaping (String) -> (any HTTPTransport)?, authenticateReplies: Bool = false, clock: @escaping () -> Date = Date.init) {
        self.vault = vault; self.queue = OfflineQueue(store: queueStore); self.cacheFor = cacheFor; self.transportFor = transportFor; self.clock = clock
        self.authenticateReplies = authenticateReplies
        cleanupConfirmed = !vault.requiresCleanupBeforePairing
        link = vault.load() == nil ? .notPaired : (authenticateReplies ? .offline : .online)
    }

    static let damagedQueue = "The changes saved on this phone cannot be read. Nothing was overwritten; new changes are not accepted until this is resolved."

    public var pendingChanges: Int { queue.operations.count }
    public var changesToReview: [QueuedChangeReview] { isPaired ? queue.needsReview : [] }

    public func discardReviewedChange(_ id: String) -> Bool {
        isPaired && queue.discardReviewed(id)
    }
    public var isPaired: Bool { (link == .online || link == .offline) && vault.load() != nil }

    private func client() -> CoreClient? {
        guard isPaired, let device = vault.load(), let identity = device.identity, let transport = transportFor(device.address) else { return nil }
        let boundTransport: any HTTPTransport
        if authenticateReplies {
            boundTransport = AuthenticatedCoreReplies(upstream: transport, fingerprint: device.fingerprint)
        } else {
            boundTransport = transport
        }
        return CoreClient(transport: boundTransport, signer: identity.signer, clientID: identity.id)
    }

    // MARK: pairing

    public func pair(inviteText: String, label: String) -> PairingOutcome {
        if !cleanupConfirmed {
            unpair()
            guard cleanupConfirmed else { return .failed("Atlas couldn’t finish clearing the previous pairing and its saved data. Try again with this phone unlocked.") }
        }
        let outcome = DevicePairing.pair(inviteText: inviteText, label: label, vault: vault, transportFor: transportFor)
        if case .paired = outcome { link = .online }
        return outcome
    }

    /// Forget the pairing on this phone: the key, the queue and everything cached are erased.
    public func unpair() {
        let removedKey = vault.erase()
        queue.clear()
        var removedCaches = true
        withheldCaches = Set(OwnDomain.allCases)
        for domain in OwnDomain.allCases {
            let cache = cacheFor(domain)
            cache.erase()
            removedCaches = cache.confirmedAbsent() && removedCaches
        }
        cleanupConfirmed = removedKey && !queue.damaged && removedCaches
        link = .notPaired
    }

    public func protectedDataMayBeAvailable() {
        guard cleanupConfirmed, !vault.requiresCleanupBeforePairing, link != .revoked else { return }
        queue.protectedDataMayBeAvailable()
        if link == .notPaired, vault.load() != nil { link = .offline }
    }

    private func revokedHere() { unpair(); link = .revoked }

    /// A refusal is a revocation only if the Core still refuses this phone's own signature on a request that asks for nothing. A stale clock, an owner-only route or a source this phone may not ask about
    /// are refusals too, and none of them may erase the queue and the saved records. A Core that cannot be reached is never a revocation.
    private func isRevoked(_ client: CoreClient) -> Bool {
        do { try client.probe(); return false } catch AtlasError.core(let code) where code == "forbidden" { return true } catch { return false }
    }

    // MARK: reading

    public struct Reading {
        public let state: LoadState<[OwnRecord]>
        public let fromCache: Bool
        public let fetchedAt: Date?
        public let page: OwnRecordsPage?
        public let cachedTotal: Int?

        public init(state: LoadState<[OwnRecord]>, fromCache: Bool, fetchedAt: Date?, page: OwnRecordsPage? = nil, cachedTotal: Int? = nil) {
            self.state = state
            self.fromCache = fromCache
            self.fetchedAt = fetchedAt
            self.page = page
            self.cachedTotal = cachedTotal
        }
    }

    /// The records of one area: from the Mac if it answers, otherwise from the cache if it is still fresh, otherwise nothing, and it says which.
    public func records(_ domain: OwnDomain, cursor: String? = nil) -> Reading {
        guard let client = client() else { return Reading(state: .unavailable(.coreUnreachable), fromCache: false, fetchedAt: nil) }
        let name = domain.rawValue
        do {
            let response = try client.records(name, cursor: cursor)
            link = .online
            let page = OwnRecordsPage(response)
            let state = RecordsOutcome.from(response)
            if cursor == nil {
                if case .loaded(let records) = state, let page { remember(records, domain, total: page.total) }
                else { withholdCache(domain) }
            }
            return Reading(state: state, fromCache: false, fetchedAt: clock(), page: page)
        } catch AtlasError.core(let code) {
            if cursor != nil && code == "conflict" {
                withholdCache(domain)
                return Reading(state: .failed("Records changed on your Mac. Refresh to open the first page again."), fromCache: false, fetchedAt: nil)
            }
            withholdCache(domain)
            if code == "forbidden" || code == "unauthenticated" {
                if isRevoked(client) { revokedHere(); return Reading(state: .denied(SyncOutcome.revoked.message), fromCache: false, fetchedAt: nil) }
                return Reading(state: .denied("Atlas did not allow that."), fromCache: false, fetchedAt: nil)
            }
            if code == "source_denied" {
                return Reading(state: .denied("Atlas is no longer allowed to read these records."), fromCache: false, fetchedAt: nil)
            }
            return Reading(state: .failed("Atlas couldn’t confirm access to these records. Refresh on your Mac and try again."), fromCache: false, fetchedAt: nil)
        } catch AtlasError.local(let code) where code == "unreachable" || code == "offline" {
            return offlineRecords(domain, cursor: cursor)
        } catch {
            withholdCache(domain)
            return Reading(state: .failed("Atlas couldn’t verify the Mac’s reply. No saved records are shown."), fromCache: false, fetchedAt: nil)
        }
    }

    private func offlineRecords(_ domain: OwnDomain, cursor: String?) -> Reading {
        link = .offline
        if cursor != nil {
            return Reading(state: .failed("The Mac can’t load another page right now. Refresh to see any saved first page."), fromCache: false, fetchedAt: nil)
        }
        if !withheldCaches.contains(domain), let data = cacheFor(domain).load() {
            if let binding = cacheBinding, let cached = try? JSONDecoder.iso.decode(CachedRecords.self, from: data),
               cached.pairingBinding == binding, !cached.isExpired(now: clock()) {
                let rows = cached.records()
                return Reading(state: rows.isEmpty ? .empty : .partial(rows, note: "Saved on this phone. Your Mac cannot be reached."), fromCache: true, fetchedAt: cached.fetchedAt, cachedTotal: cached.total)
            }
            withholdCache(domain)
        }
        return Reading(state: .unavailable(.coreUnreachable), fromCache: false, fetchedAt: nil)
    }

    private func withholdCache(_ domain: OwnDomain) {
        withheldCaches.insert(domain)
        let cache = cacheFor(domain)
        cache.erase()
        if !cache.confirmedAbsent() { _ = cache.save(Data([0])) }  // a non-record marker, if removal was denied
    }

    private var cacheBinding: String? {
        guard let device = vault.load() else { return nil }
        return [device.id, device.fingerprint, device.address].joined(separator: "\n")
    }

    private func remember(_ records: [OwnRecord], _ domain: OwnDomain, total: Int?) {
        let rows = records.map { CachedRecords.Row(id: $0.id, title: $0.title, date: $0.date, version: $0.version, fields: $0.fields) }
        let cache = cacheFor(domain)
        guard let binding = cacheBinding,
              let data = try? JSONEncoder.iso.encode(CachedRecords(fetchedAt: clock(), rows: rows, total: total, pairingBinding: binding)),
              cache.save(data), cache.load() == data else { withholdCache(domain); return }
        withheldCaches.remove(domain)
    }

    // MARK: editing offline

    /// Adds something. It is queued first (so nothing is lost if the Mac is away) and then sent if it can be.
    @discardableResult
    public func add(_ draft: RecordDraft) -> SyncOutcome {
        addWithReceipt(draft).outcome
    }

    public func addWithReceipt(_ draft: RecordDraft) -> (stored: Bool, outcome: SyncOutcome) {
        guard isPaired else { return (false, .failed("Pair this phone before saving changes.")) }
        guard queue.enqueue(create: draft, now: clock()) != nil else {
            return (false, .failed(queue.damaged ? PhoneEngine.damagedQueue : (draft.problem() ?? "Atlas could not save that on this phone.")))
        }
        let outcome = sync()
        return (outcome != .revoked, outcome)
    }

    @discardableResult
    public func archive(_ record: OwnRecord, in domain: OwnDomain) -> SyncOutcome {
        guard isPaired else { return .failed("Pair this phone before saving changes.") }
        guard queue.enqueue(archive: record, in: domain) != nil else { return .failed(queue.damaged ? PhoneEngine.damagedQueue : "Atlas could not save that on this phone.") }
        return sync()
    }

    @discardableResult
    public func sync() -> SyncOutcome {
        if queue.damaged { return .failed(PhoneEngine.damagedQueue) }
        guard !queue.operations.isEmpty else { return .nothingToSend }
        guard let client = client() else { return .offline }
        var applied = 0, duplicates = 0, rejected = 0
        var conflicts: [SyncConflict] = []
        var rounds = 0
        while !queue.operations.isEmpty && rounds < 100 {
            rounds += 1
            let batch = queue.nextBatch()
            do {
                let response = try client.sync(ops: OfflineQueue.requestOps(of: batch))
                guard SyncResults.confirms(response, batch: batch) else {
                    return .failed("Atlas couldn’t confirm the reply matched your changes. They’re still saved on this phone.")
                }
                if SyncResults.isRevoked(response) {
                    if isRevoked(client) { revokedHere(); return .revoked }
                    return .failed("Atlas couldn’t confirm whether this phone was unpaired. Your changes are still saved.")
                }
                link = .online
                let answered = SyncResults.answered(response)
                guard case .synced(let a, let d, let c, let r) = SyncResults.interpret(response) else { return SyncResults.interpret(response) }
                applied += a; duplicates += d; conflicts += c; rejected += r
                let review = SyncResults.review(response, batch: batch)
                guard queue.remove(answered, keeping: review) else {
                    return .failed("This phone couldn’t save the Mac’s receipt. Nothing was removed from the queue. Review saved changes or try again.")
                }
            } catch AtlasError.core(let code) where code == "forbidden" || code == "unauthenticated" {
                if isRevoked(client) { revokedHere(); return .revoked }
                return .failed("Atlas did not accept that. Your changes are still saved on this phone.")
            } catch {
                link = .offline
                return .offline  // what has not been answered stays queued
            }
        }
        return .synced(applied: applied, duplicates: duplicates, conflicts: conflicts, rejected: rejected)
    }

    // MARK: asking

    /// Questions need the Mac: its model, its sources and its rules. Without it the phone says so instead of guessing.
    public func ask(_ question: String, scope: [String]) -> Result<String, AtlasError> {
        guard let client = client() else { return .failure(.local("not paired")) }
        do {
            let id = try client.ask(question: question, scope: scope)
            link = .online
            return .success(id)
        } catch let error as AtlasError {
            if case .core(let code) = error, code == "forbidden" || code == "unauthenticated" { if isRevoked(client) { revokedHere() } } else if case .local = error { link = .offline }
            return .failure(error)
        } catch { return .failure(.local("unreachable")) }
    }

    /// A signed, content-free liveness check. Offline or inconclusive replies never erase local edits.
    @discardableResult
    public func refreshPairingAuthorization() -> Link {
        guard let client = client() else { return link }
        do {
            try client.probe()
            link = .online
        } catch AtlasError.core(let code) where code == "forbidden" || code == "unauthenticated" {
            if isRevoked(client) { revokedHere() } else { withholdUnverifiedRecords() }
        } catch AtlasError.local(let code) where code == "unreachable" || code == "offline" {
            link = .offline
        } catch {
            withholdUnverifiedRecords()
        }
        return link
    }

    private func withholdUnverifiedRecords() {
        for domain in OwnDomain.allCases { withholdCache(domain) }
        link = .offline
    }

    public func cachedRecordsAfterConnectionCheck(_ domain: OwnDomain) -> Reading {
        guard isPaired, link == .offline else {
            return Reading(state: .unavailable(.coreUnreachable), fromCache: false, fetchedAt: nil)
        }
        return offlineRecords(domain, cursor: nil)
    }

    /// Recheck a displayed answer through the Mac. No answer text is cached on the phone.
    public func readTaskAnswer(_ id: String) -> Result<[String: Any], AtlasError> {
        readTaskContent { client in
            let raw = try client.answer(id)
            guard raw["task_id"] as? String == id else { throw AtlasError.core(code: "internal_error") }
            return raw
        }
    }

    public func readTaskPassages(_ id: String) -> Result<[String: Any], AtlasError> {
        readTaskContent { try $0.searchOnly(id) }
    }

    private func readTaskContent(_ read: (CoreClient) throws -> [String: Any]) -> Result<[String: Any], AtlasError> {
        guard let client = client() else { return .failure(.local("not paired")) }
        do {
            let raw = try read(client)
            link = .online
            return .success(raw)
        } catch let error as AtlasError {
            if case .core(let code) = error, code == "forbidden" || code == "unauthenticated" {
                if isRevoked(client) { revokedHere() }
            } else if case .local = error {
                link = .offline
            }
            return .failure(error)
        } catch {
            link = .offline
            return .failure(.local("unreachable"))
        }
    }

    public func readHandoffs(_ id: String? = nil) -> Result<[String: Any], AtlasError> {
        guard let client = client() else { return .failure(.local("not_paired")) }
        do {
            let response = try id.map { try client.readPhoneHandoff($0) } ?? client.phoneHandoffs()
            link = .online
            return .success(response)
        } catch let error as AtlasError {
            if case .core(let code) = error, code == "forbidden" || code == "unauthenticated" {
                if isRevoked(client) { revokedHere() } else { link = .offline }
            } else if case .local = error { link = .offline }
            return .failure(error)
        } catch {
            link = .offline
            return .failure(.local("unreachable"))
        }
    }

    public func taskClient() -> CoreClient? { client() }
}

extension JSONEncoder {
    static var iso: JSONEncoder { let e = JSONEncoder(); e.dateEncodingStrategy = .iso8601; return e }
}

extension JSONDecoder {
    static var iso: JSONDecoder { let d = JSONDecoder(); d.dateDecodingStrategy = .iso8601; return d }
}
