import AtlasRemoteKit
import CryptoKit
import Foundation
import SwiftUI

/// What the screens show. Network calls run off the main thread. Nothing is shown as done unless the Core said so.
@MainActor
final class AppModel: ObservableObject {
    struct Turn: Equatable {
        var taskID: String?
        var question: String
        var state = "not sent yet"
        var answer = ""
        var quotes: [String] = []
        var finished: Bool { ["completed", "partially_completed", "failed", "cancelled", "expired"].contains(state) }
    }
    struct Row: Identifiable, Equatable {
        let id: String
        let title: String
        let detail: String
    }

    @Published private(set) var enrolment: Enrolment?
    @Published private(set) var link: LinkState = .notEnrolled
    @Published private(set) var turn: Turn?
    @Published private(set) var shared: [Row] = []
    @Published private(set) var history: [Row] = []
    @Published private(set) var attention: [Row] = []
    @Published private(set) var pending: [Row] = []
    @Published private(set) var decisions: [Row] = []
    @Published private(set) var devices: [Row] = []
    @Published private(set) var review: ApprovalSummary?
    @Published private(set) var invite: String?
    @Published private(set) var dashboardUpdatedAt: Date?
    @Published private(set) var dashboardRefreshFailed = false
    @Published var notice: String?

    private let store = KeychainEnrolmentStore()
    private let file = ClientStateFile()
    private var state = ClientState()
    private var client: CoreClient?
    private var reviewedPayload: Data?
    /// The approval whose action was already posted in this link session. Cleared when the link is lost, so a lost reply is sent again once the Core is reachable.
    private var postedApprovalID: String?

    var isOwner: Bool { enrolment?.role == .owner }
    var ownTasks: [ClientState.OwnTask] { state.ownTasks }
    var awaitingSend: Bool { state.pendingQuestion != nil }  // a second question is not accepted until this one is confirmed

    init() {
        state = file.load()
        adopt(store.load())
    }

    private func adopt(_ value: Enrolment?) {
        enrolment = value
        client = value?.client()
        link = client == nil ? .notEnrolled : .reconnecting
    }

    private func offMain<T: Sendable>(_ work: @escaping @Sendable () throws -> T) async throws -> T {
        try await Task.detached(priority: .userInitiated) { try work() }.value
    }

    /// Runs one call. A lost connection changes the link state; a `forbidden` is confirmed with the probe before this device erases itself.
    private func run<T: Sendable>(_ work: @escaping @Sendable (CoreClient) throws -> T) async -> T? {
        guard let client else { return nil }
        do {
            let value = try await offMain { try work(client) }
            link = .connected
            return value
        } catch let error as AtlasError {
            if error.outcomeUnknown {
                link = .unavailable
            } else if error == .core(code: "forbidden"), !isOwner, await revoked(client) {
                forget()
                link = .revoked
                return nil
            }
            notice = error.message
        } catch {
            notice = AtlasError.local("unknown").message
        }
        return nil
    }

    private func revoked(_ client: CoreClient) async -> Bool {
        do { try await offMain { try client.probe() } } catch { return (error as? AtlasError) == .core(code: "forbidden") }
        return false
    }

    // MARK: enrolment

    func pair(invite text: String, label: String) async {
        notice = nil
        do {
            let value = try await offMain { try DevicePairing.pair(inviteText: text, label: label) }
            try store.save(value)
            adopt(value)
        } catch let error as AtlasError {
            notice = error.message
        } catch {
            notice = "Pairing did not work."
        }
    }

    /// The Mac that hosts the Core: its key is enrolled as owner once by `apps/host/first_owner.py`, then this checks it over the owner-only socket.
    func connectAsOwner(_ candidate: Enrolment) async {
        notice = nil
        guard let client = candidate.client() else { return }
        do {
            try await offMain { try client.checkOwner() }
            try store.save(candidate)
            adopt(candidate)
        } catch let error as AtlasError {
            notice = error.message
        } catch {
            notice = "Could not connect."
        }
    }

    func forget() {
        store.erase()
        file.erase()
        state = ClientState()
        turn = nil; shared = []; history = []; attention = []; pending = []; decisions = []; devices = []; review = nil; invite = nil
        adopt(nil)
    }

    // MARK: chat

    func ask(_ question: String, includeMail: Bool) async {
        guard client != nil, state.pendingQuestion == nil else { return }
        notice = nil
        let text = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        do {
            state.pendingQuestion = try CoreClient.questionBody(text, scope: includeMail ? ["documents", "mail"] : ["documents"])
            try file.save(state)  // kept before sending, so a reconnect or relaunch re-sends this exact request
        } catch {
            state.pendingQuestion = nil
            notice = "The question could not be saved, so it was not sent."
            return
        }
        turn = Turn(question: text)
        await sendPending()
    }

    private func sendPending() async {
        guard let body = state.pendingQuestion, let client else { return }
        let question = (try? JSONSerialization.jsonObject(with: body) as? [String: Any])?["objective"] as? String ?? ""
        do {
            let id = try await offMain { try client.submit(body) }
            link = .connected
            state.pendingQuestion = nil
            state.remember(.init(id: id, question: question))
            try? file.save(state)
            turn = Turn(taskID: id, question: question, state: "queued")
        } catch let error as AtlasError where !error.outcomeUnknown {
            state.pendingQuestion = nil  // a definite refusal: nothing was created
            try? file.save(state)
            turn = nil
            notice = error.message
        } catch {
            link = .unavailable
            turn = Turn(question: question)
        }
    }

    func follow(_ taskID: String, question: String) async {
        turn = Turn(taskID: taskID, question: question, state: "checking")
        await poll()
    }

    private func poll() async {
        guard var current = turn, let id = current.taskID, !current.finished else { return }
        guard let value: String = await run({ try $0.task(id)["state"] as? String ?? "failed" }) else { return }
        current.state = value
        if value == "completed" || value == "partially_completed" {
            guard let reply: (String, [String]) = await run({ client in
                let answer = try client.answer(id)
                let quotes = (answer["citations"] as? [[String: Any]] ?? []).compactMap { $0["quote"] as? String }
                return (answer["answer"] as? String ?? "", quotes)
            }) else { return }
            (current.answer, current.quotes) = reply
        }
        if turn?.taskID == id { turn = current }
    }

    func cancel() async {
        guard let id = turn?.taskID else { return }
        _ = await run { try $0.cancel(id) }
        await poll()  // shows what the Core says, which may be that it had already finished
    }

    func refresh() async {
        guard client != nil else { return }
        if link != .connected { link = .reconnecting }
        guard await run({ try $0.probe() }) != nil else {
            postedApprovalID = nil  // the link was lost: an unconfirmed approval may be sent again when it returns
            return
        }
        await sendPending()
        await finishApproved()
        await poll()
    }

    // MARK: dashboard and history

    nonisolated private static func rows(_ values: [[String: Any]], id: String, title: ([String: Any]) -> String, detail: ([String: Any]) -> String) -> [Row] {
        values.compactMap { value in (value[id] as? String).map { Row(id: $0, title: title(value), detail: detail(value)) } }
    }

    func loadDashboard() async {
        dashboardRefreshFailed = false
        if isOwner {
            guard let latest: [Row] = await run({ client in
                try client.attention().enumerated().map { item in
                    Row(id: item.element["key"] as? String ?? String(item.offset), title: item.element["title"] as? String ?? "", detail: item.element["kind"] as? String ?? "")
                }
            }) else {
                dashboardRefreshFailed = true
                return
            }
            attention = latest
            await loadApprovals()
        } else {
            guard let latest: [Row] = await run({ client in
                Self.rows(try client.handoffs(), id: "task_id", title: { $0["question"] as? String ?? "" }, detail: { $0["state"] as? String ?? "" })
            }) else {
                dashboardRefreshFailed = true
                return
            }
            shared = latest
        }
        dashboardUpdatedAt = Date()
    }
    private func loadShared() async {
        shared = await run { client in
            Self.rows(try client.handoffs(), id: "task_id", title: { $0["question"] as? String ?? "" }, detail: { $0["state"] as? String ?? "" })
        } ?? []
    }

    func loadHistory(_ query: String) async {
        if isOwner {
            history = await run { client in
                Self.rows(try client.conversations(query), id: "task_id", title: { $0["question"] as? String ?? "" }, detail: { $0["state"] as? String ?? "" })
            } ?? []
            await loadDevices()
        } else {
            await loadShared()
        }
    }

    func openShared(_ row: Row) async {
        let id = row.id
        guard let reply: (String, String) = await run({ client in
            let value = try client.handoff(id)
            let answer = value["answer"] as? [String: Any]
            return (value["state"] as? String ?? "", answer?["answer"] as? String ?? "")
        }) else { return }
        turn = Turn(taskID: nil, question: row.title, state: reply.0, answer: reply.1)
    }

    func share(_ taskID: String, with deviceID: String) async {
        if await run({ try $0.share(taskID, with: deviceID) }) != nil { notice = "Shared with that device." }
    }

    // MARK: approvals (owner client only; the Core refuses a paired device)

    func loadApprovals() async {
        guard isOwner else { return }
        pending = await run { client in
            Self.rows(try client.pendingApprovals(), id: "approval_id",
                      title: { ApprovalDescriber.standardTitle($0["action"] as? String ?? "") ?? $0["action"] as? String ?? "" },
                      detail: { $0["expires_at"] as? String ?? "" })
        } ?? []
        decisions = await run { client in
            Self.rows(try client.approvalHistory(), id: "approval_id", title: { $0["action"] as? String ?? "" }, detail: { $0["state"] as? String ?? "" })
        } ?? []
    }

    func openReview(_ approvalID: String) async {
        review = nil
        guard let found: (String, Data, Int) = await run({ client in
            let value = try client.reviewApproval(approvalID)
            let outcome = value["outcome"] as? [String: Any] ?? [:]
            let payload = try JSONSerialization.data(withJSONObject: outcome["exact_payload"] as? [String: Any] ?? [:], options: [.sortedKeys])
            return (value["action"] as? String ?? "", payload, outcome["category"] as? Int ?? 0)
        }) else { return }
        guard let payload = try? JSONSerialization.jsonObject(with: found.1) as? [String: Any],
              let summary = ApprovalDescriber.describe(approvalID: approvalID, action: found.0, payload: payload, category: found.2) else {
            notice = "This client cannot describe that action, so it cannot be approved here."
            return
        }
        reviewedPayload = found.1
        review = summary
    }

    func decide(approve: Bool) async {
        guard let summary = review, let payload = reviewedPayload else { return }
        let id = summary.approvalID
        review = nil
        if approve {
            state.approvedAction = ApprovedAction(approvalID: id, action: summary.action, payload: payload)
            guard (try? file.save(state)) != nil else { state.approvedAction = nil; return }
            guard await run({ try $0.approve(id) }) == true else { return }
            await finishApproved()
        } else {
            _ = await run { try $0.decline(id) }
        }
        await loadApprovals()
    }

    /// Sends an approved action once per link session; the 3-second refresh only re-checks the Core. The same approval gives the same idempotency key every time.
    /// "Done." is shown only when the Core reports status "done". Any other reply, or an unconfirmed one, says so.
    private func finishApproved() async {
        guard isOwner, let approved = state.approvedAction, let client else { return }
        guard postedApprovalID != approved.approvalID else { return }  // already posted; wait for the link to be lost and restored
        postedApprovalID = approved.approvalID
        do {
            let status = try await offMain { try client.execute(approved)["status"] as? String }
            notice = status == "done" ? "Done." : status.map { "Not done (\($0)). Check Approvals." } ?? "Could not confirm the action. Check Approvals."
        } catch let error as AtlasError where !error.outcomeUnknown {
            notice = error.message
        } catch {
            link = .unavailable
            notice = "Waiting to confirm the action. Check Approvals."
            return  // unconfirmed: kept, and sent again once the link is lost and restored
        }
        state.approvedAction = nil
        try? file.save(state)
    }

    // MARK: devices (owner client only)

    func loadDevices() async {
        guard isOwner else { return }
        devices = await run { client in
            Self.rows(try client.devices(), id: "device_id", title: { $0["label"] as? String ?? "" },
                      detail: { ($0["revoked"] as? Bool ?? false) ? "removed" : "paired " + ($0["paired_at"] as? String ?? "") })
        } ?? []
    }

    func makeInvite(address: String) async {
        invite = nil
        guard let offer: [String: String] = await run({ try $0.deviceOffer().compactMapValues { $0 as? String } }) else { return }
        invite = PairingInvite.make(offer: offer, address: address)?.text
        if invite == nil { notice = "Use your private network address, such as https://100.64.0.1:8765." }
    }

    func revoke(_ deviceID: String) async {
        _ = await run { try $0.revoke(deviceID) }
        await loadDevices()
    }
}
