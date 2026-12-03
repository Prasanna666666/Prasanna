import AtlasKit
import Foundation

/// What the screens show. Every network call runs off the main thread; the engine decides what each answer means.
@MainActor
final class PhoneModel: ObservableObject {
    struct Turn: Identifiable { let id = UUID(); let question: String; var answer: AnswerView?; var failure: String?; var running = true }

    private let session: PhoneSession
    private var answerWait: Task<Void, Never>?
    @Published var link: PhoneEngine.Link
    @Published var pending = 0
    @Published var message: String?
    @Published var readings: [OwnDomain: PhoneEngine.Reading] = [:]
    @Published var turns: [Turn] = []
    @Published private(set) var unpairing = false

    init() {
        let session = PhoneSession(engine: PhoneEngine(vault: KeychainVault(), queueStore: FileBlob(name: "queue"), cacheFor: { FileBlob(name: "cache-" + $0.rawValue) }, transportFor: { RemoteHTTP(address: $0) }))
        self.session = session
        link = session.initialState.link
        pending = session.initialState.pending
    }

    var isPaired: Bool { !unpairing && link != .notPaired && link != .revoked }
    var busy: Bool { turns.contains(where: \.running) }

    @discardableResult
    private func apply(_ state: PhoneSession.State) -> Bool {
        link = state.link
        pending = state.pending
        guard link != .revoked else {
            readings = [:]
            turns = []
            answerWait?.cancel()
            message = SyncOutcome.revoked.message
            return false
        }
        return true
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
        answerWait?.cancel()
        readings = [:]
        turns = []
        pending = 0
        if let state = await session.unpair() { apply(state) }
        message = nil
        unpairing = false
    }

    func load(_ domain: OwnDomain) async {
        guard isPaired, let (reading, state) = await session.perform({ $0.records(domain) }), apply(state) else { return }
        readings[domain] = reading
    }

    func add(_ draft: RecordDraft) async {
        guard isPaired, let (outcome, state) = await session.perform({ $0.add(draft) }), apply(state) else { return }
        message = outcome.message
        await load(draft.domain)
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

    /// Ask the Mac a question. The Mac's model, sources and rules answer; with no connection the phone says so.
    func ask(_ question: String, scope: [String]) {
        let text = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard isPaired, !text.isEmpty, !busy else { return }
        let turn = Turn(question: text)
        turns.append(turn)
        answerWait = Task { await waitForAnswer(turn.id, question: text, scope: scope) }
    }

    func stopWaiting(for turn: UUID) {
        guard let index = turns.firstIndex(where: { $0.id == turn && $0.running }) else { return }
        answerWait?.cancel()
        turns[index].running = false
        turns[index].failure = "This phone stopped waiting. Check your Mac for the task."
    }

    private func waitForAnswer(_ turn: UUID, question: String, scope: [String]) async {
        defer { if let index = turns.firstIndex(where: { $0.id == turn }) { turns[index].running = false } }
        guard !Task.isCancelled else { return }
        guard let ((started, client), state) = await session.perform({ engine in
            let result = engine.ask(question, scope: scope)
            return (result, engine.taskClient())
        }), apply(state), !Task.isCancelled else { return }
        guard case .success(let id) = started, let client else {
            if let index = turns.firstIndex(where: { $0.id == turn }) {
                turns[index].failure = "Your Mac cannot be reached. Questions need your Mac."
            }
            return
        }
        do {
            try await PhoneAnswerWait.untilTerminal {
                try await Task.detached { try client.state(id) }.value
            }
            try Task.checkCancellation()
            let answer = AnswerView(try await Task.detached { try client.answer(id) }.value)
            try Task.checkCancellation()
            if let index = turns.firstIndex(where: { $0.id == turn }) { turns[index].answer = answer }
        } catch is CancellationError {
            return
        } catch PhoneAnswerWait.Failure.timedOut {
            if let index = turns.firstIndex(where: { $0.id == turn }) {
                turns[index].failure = "This phone did not receive an answer in time. Check your Mac for the task."
            }
        } catch {
            if !Task.isCancelled, let index = turns.firstIndex(where: { $0.id == turn }) {
                turns[index].failure = (error as? AtlasError)?.message ?? "Atlas could not finish that."
            }
        }
    }
}
