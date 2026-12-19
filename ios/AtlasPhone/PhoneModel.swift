import AtlasKit
import Combine
import Foundation

/// What the screens show. Every network call runs off the main thread; the engine decides what each answer means.
@MainActor
final class PhoneModel: ObservableObject {
    struct Turn: Identifiable {
        let id = UUID()
        let question: String
        var taskID: String?  // completed, re-readable answer only
        var remoteTaskID: String?
        var stopRequested = false
        var stopAcknowledged = false
        var phase: TaskPhase = .unknown
        var ending: TaskEnding?
        var answer: AnswerView?
        var found: SearchOnlyView?
        var failure: String?
        var running = true
        var waitTicket = UUID()
    }

    private let session: PhoneSession
    private var answerWait: Task<Void, Never>?
    private var answerVisibility = ResultGeneration()
    private var displayExpiry: Task<Void, Never>?
    @Published private(set) var recordsVisible = false
    private var foreground = false
    private var checkingAnswer = false
    private var selectedAnswer: UUID?
    private var selectedFound: UUID?
    @Published private(set) var checkingFound = false
    private var evidenceTarget: (turn: UUID, index: Int)?
    private var evidenceRequest: UUID?
    @Published var showingEvidence = false
    @Published private(set) var evidence: LoadState<CitationInspection> = .idle
    private let cleanupUnconfirmed = "This phone stopped using the pairing, but Atlas couldn’t confirm that all saved data was erased. Keep it unlocked and try again before pairing."
    private let accessUnconfirmed = "Atlas hid this answer because it couldn’t confirm access. Check again when your Mac is reachable."
    @Published private(set) var checkingConnection = false
    @Published var link: PhoneEngine.Link
    @Published var pending = 0
    @Published private(set) var changesToReview: [QueuedChangeReview] = []
    @Published var message: String?
    @Published var readings: [OwnDomain: PhoneEngine.Reading] = [:]
    @Published var turns: [Turn] = []
    @Published private(set) var unpairing = false

    convenience init() {
        self.init(session: PhoneSession(engine: PhoneEngine(vault: KeychainVault(), queueStore: FileBlob(name: "queue"),
                  cacheFor: { FileBlob(name: "cache-" + $0.rawValue) }, transportFor: { RemoteHTTP(address: $0) }, authenticateReplies: true)))
    }

    private init(session: PhoneSession) {
        self.session = session
        link = session.initialState.link
        pending = session.initialState.pending
        changesToReview = session.initialState.changesToReview
    }

    #if DEBUG
    private var accessibilityFixture = false
    private var fixtureEvidence: CitationInspection?

    /// Exercises the real paired-screen layout without opening the real vault, cache, transport or location services.
    static func accessibilityTestFixture() -> PhoneModel {
        let session = PhoneSession(engine: PhoneEngine(vault: MemoryVault(), queueStore: MemoryBlob(),
                                                        cacheFor: { _ in MemoryBlob() }, transportFor: { _ in nil }))
        let model = PhoneModel(session: session)
        model.accessibilityFixture = true
        model.link = .offline
        let sha = String(repeating: "a", count: 64)
        let locator: [String: Any] = ["kind": "page", "page": 2]
        let source: [String: Any] = ["source_id": "synthetic-ax-example", "source_type": "documents",
                                     "version_sha256": sha, "locator": locator, "span": ["start": 0, "end": 41]]
        let answer = "Synthetic answer: the exact amount is EUR 12.50."
        let quote = "The synthetic example states EUR 12.50."
        var turn = Turn(question: "What is in the accessibility example?")
        turn.taskID = "synthetic-ax-task"
        turn.running = false
        turn.answer = AnswerView(["answer": answer, "citations": [["quote": quote, "evidence": source]]])
        model.turns = [turn]
        model.fixtureEvidence = CitationInspector.from([
            "text": quote, "citation_index": 0, "evidence": source, "location": locator,
            "version": ["version_sha256": sha, "dated_kind": "unknown"],
            "why": ["checked": true, "summary": "A synthetic passage used by the accessibility test."],
        ])
        return model
    }
    #endif

    var isPaired: Bool { !unpairing && link != .notPaired && link != .revoked }
    var busy: Bool { turns.contains(where: \.running) }

    @discardableResult
    private func apply(_ state: PhoneSession.State) -> Bool {
        link = state.link
        pending = state.pending
        changesToReview = state.changesToReview
        guard link != .revoked else {
            answerVisibility.advance()
            selectedAnswer = nil
            selectedFound = nil
            closeEvidence()
            hideAnswers()
            readings = [:]
            turns = []
            answerWait?.cancel()
            message = state.cleanupConfirmed ? SyncOutcome.revoked.message : cleanupUnconfirmed
            return false
        }
        return true
    }

    func refreshProtectedData() async {
        guard !unpairing, let (_, state) = await session.perform({ $0.protectedDataMayBeAvailable() }) else { return }
        apply(state)
    }

    func pair(inviteText: String, label: String) async {
        guard !unpairing else { return }
        message = nil
        guard let (outcome, state) = await session.perform({ $0.pair(inviteText: inviteText, label: label) }), apply(state) else { return }
        if case .failed(let text) = outcome { message = text }
    }

    func unpair() async {
        guard !unpairing else { return }
        unpairing = true
        answerVisibility.advance()
        selectedAnswer = nil
        selectedFound = nil
        closeEvidence()
        hideAnswers()
        answerWait?.cancel()
        readings = [:]
        recordRequests = [:]
        turns = []
        pending = 0
        changesToReview = []
        if let state = await session.unpair() {
            apply(state)
            message = state.cleanupConfirmed ? nil : cleanupUnconfirmed
        }
        unpairing = false
    }

    private var recordRequests: [OwnDomain: UUID] = [:]

    func load(_ domain: OwnDomain, cursor: String? = nil) async {
        guard isPaired, recordsVisible, !Task.isCancelled else { return }
        let ticket = UUID()
        recordRequests[domain] = ticket
        guard let (reading, state) = await session.perform({ $0.records(domain, cursor: cursor) }),
              !Task.isCancelled, recordsVisible, recordRequests[domain] == ticket, apply(state) else { return }
        readings[domain] = reading
    }

    func add(_ draft: RecordDraft) async -> Bool {
        guard isPaired, let (receipt, state) = await session.perform({ $0.addWithReceipt(draft) }), apply(state) else { return false }
        message = receipt.outcome.message
        await load(draft.domain)
        return receipt.stored
    }

    func archive(_ record: OwnRecord, in domain: OwnDomain) async {
        guard isPaired, let (outcome, state) = await session.perform({ $0.archive(record, in: domain) }), apply(state) else { return }
        message = outcome.message
        await load(domain)
    }

    func sync() async {
        guard isPaired, let (outcome, state) = await session.perform({ $0.sync() }), apply(state) else { return }
        message = outcome.message
    }

    func discardReviewedChange(_ id: String) async {
        guard isPaired, let (removed, state) = await session.perform({ $0.discardReviewedChange(id) }), apply(state) else { return }
        if !removed { message = "Atlas couldn’t confirm that it removed the local review copy." }
    }

    /// Ask the Mac a question. The Mac's model, sources and rules answer; with no connection the phone says so.
    func ask(_ question: String, scope: [String]) {
        #if DEBUG
        if accessibilityFixture { return }
        #endif
        guard isPaired, !busy, let text = AskDraft.accepted(question) else { return }
        closeEvidence()
        selectedFound = nil
        answerVisibility.advance()
        hideAnswers()
        let turn = Turn(question: text)
        turns.append(turn)
        answerWait = Task { await waitForAnswer(turn.id, ticket: turn.waitTicket, question: text, scope: scope) }
    }

    func stopTask(for turn: UUID) async {
        guard let index = turns.firstIndex(where: { $0.id == turn && $0.running }), !turns[index].stopRequested else { return }
        turns[index].stopRequested = true
        if let remoteID = turns[index].remoteTaskID { await requestCoreStop(for: turn, remoteID: remoteID) }
    }

    private func requestCoreStop(for turn: UUID, remoteID: String) async {
        let response = await session.perform { engine -> Bool in
            guard let client = engine.taskClient() else { return false }
            do { try client.cancel(remoteID); return true }
            catch { return false }
        }
        guard let (acknowledged, state) = response, apply(state),
              let index = turns.firstIndex(where: { $0.id == turn && $0.remoteTaskID == remoteID && $0.ending == nil && $0.taskID == nil })
        else { return }
        if acknowledged {
            turns[index].stopAcknowledged = true
        } else if turns[index].running {
            turns[index].stopRequested = false
            turns[index].failure = "Atlas couldn’t confirm the Stop request. This phone is still checking the task."
        }
    }

    func stopWaiting(for turn: UUID) {
        guard let index = turns.firstIndex(where: { $0.id == turn && $0.running }) else { return }
        answerWait?.cancel()
        turns[index].running = false
        turns[index].failure = "This phone stopped waiting. Check your Mac for the task."
    }

    func reopenTask(for turn: UUID) {
        guard isPaired, foreground, !busy,
              let index = turns.firstIndex(where: { $0.id == turn && $0.ending == nil && $0.taskID == nil }),
              let id = turns[index].remoteTaskID else { return }
        let ticket = UUID()
        turns[index].waitTicket = ticket
        turns[index].running = true
        turns[index].failure = nil
        answerWait = Task {
            defer { finishWaiting(turn, ticket: ticket) }
            let reply = await session.perform { $0.taskClient() }
            guard let current = activeWaitIndex(turn, ticket: ticket, remoteID: id) else { return }
            guard let (client, state) = reply, apply(state), let client else {
                if let i = activeWaitIndex(turn, ticket: ticket, remoteID: id) { turns[i].failure = "This phone couldn’t reach your Mac." }
                return
            }
            if turns[current].stopRequested && !turns[current].stopAcknowledged {
                await requestCoreStop(for: turn, remoteID: id)
            }
            await waitForExistingTask(turn, ticket: ticket, remoteID: id, client: client)
        }
    }

    func showAnswersWhileActive(_ active: Bool) async {
        foreground = active
        answerVisibility.advance()
        closeEvidence()
        hideAnswers()
        if !active { recordRequests = [:]; readings = [:] }
        recordsVisible = active
        guard active else { return }
        while foreground && !Task.isCancelled {
            await refreshForegroundAuthorization()
            do { try await Task.sleep(for: .seconds(10)) } catch { return }
        }
    }

    func refreshForegroundAuthorization() async {
        guard isPaired, foreground, !checkingConnection else { return }
        checkingConnection = true
        defer { checkingConnection = false }
        let ticket = answerVisibility.token()
        let currentRequests = recordRequests
        let domains = Array(readings.keys)
        let checked = await session.perform { engine in
            let link = engine.refreshPairingAuthorization()
            var cached: [OwnDomain: PhoneEngine.Reading] = [:]
            if link == .offline {
                for domain in domains { cached[domain] = engine.cachedRecordsAfterConnectionCheck(domain) }
            }
            return (link, cached)
        }
        guard !Task.isCancelled, foreground, answerVisibility.isCurrent(ticket),
              let ((updated, cached), state) = checked, apply(state) else { return }
        guard updated == .online else {
            answerVisibility.advance()
            closeEvidence()
            hideAnswers()
            for domain in domains where recordRequests[domain] == currentRequests[domain] {
                readings[domain] = cached[domain]
            }
            return
        }
        if let selectedFound {
            await checkFound(selectedFound)
            return
        }
        let turn = selectedAnswer.flatMap { id in turns.first(where: { $0.id == id }) } ?? turns.last
        if let turn, !turn.running, turn.taskID != nil { await checkAnswer(turn.id) }
    }

    private func hideAnswers() {
        displayExpiry?.cancel()
        displayExpiry = nil
        for index in turns.indices {
            turns[index].answer = nil
            turns[index].found = nil
            if turns[index].ending?.kind == .insufficientEvidence {
                turns[index].ending = TaskEnding(kind: .insufficientEvidence)
            }
        }
    }

    // A slow or suspended connection check cannot extend the time private content remains visible.
    private func expireDisplayedContent() {
        displayExpiry?.cancel()
        let ticket = answerVisibility.token()
        displayExpiry = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(15)) } catch { return }
            guard let self, !Task.isCancelled, self.answerVisibility.isCurrent(ticket) else { return }
            self.answerVisibility.advance()
            self.closeEvidence()
            self.hideAnswers()
        }
    }

    /// A shared question is live-only and never enters the phone's cached records or local Ask history.
    func readHandoffs(_ id: String? = nil) async throws -> [String: Any] {
        let ticket = answerVisibility.token()
        guard foreground, isPaired, !Task.isCancelled,
              let (reply, state) = await session.perform({ $0.readHandoffs(id) }),
              !Task.isCancelled, foreground, isPaired, answerVisibility.isCurrent(ticket), apply(state)
        else { throw AtlasError.core(code: "not_found") }
        return try reply.get()
    }

    func checkFound(_ turn: UUID) async {
        guard !checkingFound, !checkingAnswer, isPaired, foreground,
              let original = turns.first(where: { $0.id == turn }),
              original.ending?.kind == .failed(.modelUnavailable), let id = original.remoteTaskID else { return }
        checkingFound = true
        selectedFound = turn
        selectedAnswer = nil
        closeEvidence()
        hideAnswers()
        answerVisibility.advance()
        let ticket = answerVisibility.token()
        defer { checkingFound = false }
        let reply = await session.perform { $0.readTaskPassages(id) }
        guard !Task.isCancelled, foreground, answerVisibility.isCurrent(ticket),
              let index = turns.firstIndex(where: { $0.id == turn }) else { return }
        guard let (result, state) = reply, apply(state) else { return }
        guard case .success(let raw) = result, let found = SearchOnlyView.from(raw) else {
            turns[index].failure = "Atlas couldn’t confirm access to those passages. No results are shown."
            return
        }
        turns[index].failure = nil
        turns[index].found = found
        expireDisplayedContent()
    }

    func checkAnswer(_ turn: UUID) async {
        guard !checkingAnswer, !checkingFound, isPaired, foreground,
              let id = turns.first(where: { $0.id == turn })?.taskID else { return }
        checkingAnswer = true
        selectedAnswer = turn
        selectedFound = nil
        evidenceRequest = nil
        if evidenceTarget?.turn == turn { evidence = .loading } else if showingEvidence { closeEvidence() }
        hideAnswers()  // a stale answer isn't displayed during the live permission check
        let ticket = answerVisibility.token()
        defer { checkingAnswer = false }
        let reply = await session.perform { $0.readTaskAnswer(id) }
        guard !Task.isCancelled, foreground, answerVisibility.isCurrent(ticket),
              let index = turns.firstIndex(where: { $0.id == turn }) else { return }
        guard let (result, state) = reply, apply(state) else { return }
        guard case .success(let raw) = result else {
            closeEvidence()
            turns[index].answer = nil
            turns[index].failure = accessUnconfirmed
            turns[index].ending = nil
            return
        }
        if (raw["limitations"] as? [String])?.contains("answer_withheld") == true {
            closeEvidence()
            turns[index].answer = nil
            turns[index].failure = Withdrawal.removedNotice
            turns[index].ending = nil
        } else {
            let ending = TaskEnding.answered(turns[index].phase, answer: raw)
            turns[index].ending = ending
            turns[index].failure = nil
            if ending.kind != .insufficientEvidence {
                turns[index].answer = AnswerView(raw)
                expireDisplayedContent()
                if let target = evidenceTarget, target.turn == turn {
                    await showEvidence(for: turn, index: target.index)
                }
            } else {
                closeEvidence()
                turns[index].answer = nil
            }
        }
    }

    func showEvidence(for turn: UUID, index: Int) async {
        #if DEBUG
        if accessibilityFixture {
            guard turns.first?.id == turn, index == 0, let fixtureEvidence else { return }
            showingEvidence = true
            evidence = .loaded(fixtureEvidence)
            return
        }
        #endif
        guard foreground, isPaired, let active = turns.first(where: { $0.id == turn }),
              let taskID = active.taskID, let cited = active.answer?.citations.first(where: { $0.id == index }) else { return }
        let request = UUID(), access = answerVisibility.token()
        evidenceRequest = request
        evidenceTarget = (turn, index)
        showingEvidence = true
        evidence = .loading
        guard let (client, state) = await session.perform({ $0.taskClient() }), apply(state), let client else {
            if evidenceRequest == request { evidence = .unavailable(.coreUnreachable) }
            return
        }
        guard !Task.isCancelled, foreground, evidenceRequest == request, answerVisibility.isCurrent(access) else { return }
        let inspection = await CitationInspector.load(client: client, taskID: taskID, index: index, expecting: cited)
        guard !Task.isCancelled, foreground, isPaired, evidenceRequest == request, answerVisibility.isCurrent(access),
              turns.first(where: { $0.id == turn && $0.taskID == taskID })?.answer?.citations.contains(where: { $0.refersToSameEvidence(as: cited) }) == true
        else { return }
        evidence = inspection
    }

    func closeEvidence() {
        showingEvidence = false
        evidence = .idle
        evidenceTarget = nil
        evidenceRequest = nil
    }

    private func finishWaiting(_ turn: UUID, ticket: UUID) {
        if let index = turns.firstIndex(where: { $0.id == turn && $0.waitTicket == ticket }) {
            turns[index].running = false
        }
    }

    private func waitForAnswer(_ turn: UUID, ticket: UUID, question: String, scope: [String]) async {
        defer { finishWaiting(turn, ticket: ticket) }
        guard !Task.isCancelled else { return }
        guard let ((started, client), state) = await session.perform({ engine in
            let result = engine.ask(question, scope: scope)
            return (result, engine.taskClient())
        }), apply(state),
              let index = turns.firstIndex(where: { $0.id == turn && $0.waitTicket == ticket })
        else { return }
        guard case .success(let id) = started else {
            if !Task.isCancelled {
                turns[index].failure = "This phone couldn’t confirm your question reached the Mac. Check Mac history before asking again."
            }
            return
        }
        // Stopping the wait does not withdraw a submission already sent. Keep its receipt for an explicit recheck.
        turns[index].remoteTaskID = id
        if turns[index].stopRequested { await requestCoreStop(for: turn, remoteID: id) }
        guard !Task.isCancelled, let current = activeWaitIndex(turn, ticket: ticket, remoteID: id) else { return }
        guard let client else {
            turns[current].failure = "This phone couldn’t reach your Mac. Check the original task when it reconnects."
            return
        }
        await waitForExistingTask(turn, ticket: ticket, remoteID: id, client: client)
    }

    private func activeWaitIndex(_ turn: UUID, ticket: UUID, remoteID: String) -> Int? {
        guard !Task.isCancelled, isPaired else { return nil }
        return turns.firstIndex { $0.id == turn && $0.waitTicket == ticket && $0.remoteTaskID == remoteID && $0.running }
    }

    private func waitForExistingTask(_ turn: UUID, ticket: UUID, remoteID id: String, client: CoreClient) async {
        guard activeWaitIndex(turn, ticket: ticket, remoteID: id) != nil else { return }
        do {
            let status = try await PhoneAnswerWait.terminalStatus(reconnectPolls: 20) {
                try await Task.detached { try client.phoneTaskStatus(id) }.value
            }
            try Task.checkCancellation()
            guard let index = activeWaitIndex(turn, ticket: ticket, remoteID: id) else { return }
            turns[index].phase = status.phase
            turns[index].failure = nil
            guard status.phase == .completed || status.phase == .completedWithLimitations else {
                if let ending = TaskEnding.ended(status.phase, reason: status.reason) {
                    turns[index].ending = ending
                } else {
                    turns[index].failure = "This phone couldn’t confirm how the task ended. Check your Mac."
                }
                return
            }
            turns[index].taskID = id
            answerVisibility.advance()
            selectedAnswer = turn
            hideAnswers()
            await checkAnswer(turn)
        } catch is CancellationError {
            return
        } catch PhoneAnswerWait.Failure.timedOut {
            if let index = activeWaitIndex(turn, ticket: ticket, remoteID: id) {
                turns[index].failure = "This phone did not receive an answer in time. Check your Mac for the task."
            }
        } catch AtlasError.local {
            if let index = activeWaitIndex(turn, ticket: ticket, remoteID: id) {
                turns[index].failure = "This phone lost contact with your Mac. Check the original task to see how it ended."
            }
        } catch {
            if let index = activeWaitIndex(turn, ticket: ticket, remoteID: id) {
                turns[index].failure = (error as? AtlasError)?.message ?? "Atlas could not confirm how the task ended."
            }
        }
    }
}
