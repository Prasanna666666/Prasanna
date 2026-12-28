import Foundation
import SwiftUI
import UIKit
import AtlasMacClient
import AtlasRemoteKit

/// A verified paired-device connection must be supplied by the future private
/// transport/pairing integration. No owner key, arbitrary host or credential
/// is selected by this app.
struct MobileSession: Sendable {
    let client: NativeCoreClient
    let allowedSources: Set<String>

    init(verifiedConnection: any SignedAtlasCoreConnection, allowedSources: Set<String>) {
        let scope = allowedSources.intersection(["documents", "mail"])
        self.allowedSources = scope
        self.client = NativeCoreClient(connection: verifiedConnection, role: .pairedDevice(allowedSources: scope))
    }
}

/// The Mac rail, in the Mac's order (NA-10, NA-60). Home holds the Ask field and the conversation, as on the Mac.
/// On a phone the rail is one list; on iPad it is the sidebar.
enum MobileDestination: String, CaseIterable, Identifiable {
    case home = "Home", today = "Today", photos = "Photos", documents = "Documents", mail = "Mail", health = "Health"
    case travel = "Travel", finance = "Finance", energy = "Home & Energy", activity = "Activity", settings = "Settings"
    var id: String { rawValue }
    /// NA-60: the phone's tab bar, in order Today, Chat, Money, Me; everything else sits under "More".
    static let phoneTabs: [MobileDestination] = [.today, .home, .finance, .settings]
    static let phoneMore: [MobileDestination] = allCases.filter { !phoneTabs.contains($0) }
    /// The name the owner sees for the destinations renamed on the phone (Home is the Chat tab, Finance is Money, Settings is Me).
    var tabTitle: String {
        switch self {
        case .home: return "Chat"
        case .finance: return "Money"
        case .settings: return "Me"
        default: return rawValue
        }
    }
    var symbol: String {
        switch self {
        case .today: return "sun.max"
        case .activity: return "list.bullet.rectangle"
        case .home: return "house"
        case .photos: return "photo.on.rectangle"
        case .documents: return "doc.text"
        case .mail: return "envelope"
        case .health: return "heart"
        case .travel: return "airplane"
        case .finance: return "chart.line.uptrend.xyaxis"
        case .energy: return "bolt"
        case .settings: return "gearshape"
        }
    }
}

enum MobileLinkState: Equatable {
    case unavailable, checking, authorized, reconnecting, failed(String)
    var text: String {
        switch self {
        case .unavailable: return "Not connected to a paired Mac yet."
        case .checking: return "Checking the paired connection…"
        case .authorized: return "Private Core connected"
        case .reconnecting: return "Connection lost. Reconnecting; nothing is being sent again."
        case .failed(let reason): return reason
        }
    }
}

/// NA-31, NA-32: the lifecycle words the owner sees, as the Mac app shows them (DesignSystem.swift lifecycleLabel).
extension TaskPhase {
    var lifecycleLabel: String {
        switch self {
        case .requested: return "Received"
        case .policyChecked: return "Checking access"
        case .queued: return "Waiting"
        case .running: return "Working"
        case .retrieved: return "Searching sources"
        case .drafted: return "Preparing an answer"
        case .verified: return "Checking the answer"
        case .waitingForOwner: return "Waiting for you"
        case .completed: return "Completed"
        case .partiallyCompleted: return "Completed with limitations"
        case .failed: return "Failed"
        case .cancelled: return "Cancelled"
        case .expired: return "Expired"
        }
    }
}

struct MobileTurn: Identifiable {
    let id: UUID
    let request: TaskRequest
    var task: TaskRecord?
    var answer: AnswerEnvelope?
    var issue: String?
    var abandoned = false
    /// The answer as the Core streams it (partial_answer events), shown as the answer until the final one replaces it.
    var streamed = StreamedAnswer()
    /// What the Core has done for this question so far, for the one closed line above the reply.
    var work: TaskWork?
    /// A small copy of the picture sent with this question, kept in memory for this chat only.
    var picture: UIImage?
    var question: String { request.objective }
    var pending: Bool { !abandoned && (task.map { !$0.state.terminal } ?? true) }
    var taskID: String? { task?.taskId }
}

@MainActor
final class MobileState: ObservableObject {
    @Published var draft = ""
    /// A page's next step asks the root to open another destination (set by openNextStep, cleared by the root).
    @Published var requestedDestination: MobileDestination?

    /// Opens the destination where a page's one next step is done, with optional Ask text ready in the composer.
    func openNextStep(_ destination: MobileDestination, draft text: String? = nil) {
        if let text { draft = text }
        requestedDestination = destination
    }
    @Published var selectedSources: Set<String> = []
    @Published var temporary = false
    @Published private(set) var internetForAnswers: Bool?  // the Core's owner switch; nil when the paired Core cannot be asked
    @Published var attachment: MobileAttachment? { didSet { photoSeen = nil; isLooking = false } }
    /// CHAT-03: what this iPhone recognised in the attached picture. Only these words go with the question; the picture stays here.
    @Published private(set) var photoSeen: String?
    @Published private(set) var isLooking = false
    @Published var attachmentNotice: String?
    @Published private(set) var linkState: MobileLinkState = .unavailable
    @Published private(set) var turns: [MobileTurn] = []
    @Published private(set) var handoffs: HandoffList?
    /// UC-L16: the Core's last cache ruling for this device; nil after a purge or a refusal.
    @Published private(set) var cacheRuling: DeviceCacheRuling?
    @Published private(set) var handoffAnswer: ContinuitySnapshot?
    @Published private(set) var handoffExpiry: Date?
    @Published private(set) var handoffNotice: String?
    @Published private(set) var isSubmitting = false
    @Published private(set) var isReadingHandoff = false
    @Published private(set) var citationText: String?
    @Published private(set) var citationNotice: String?
    @Published private var currentConversationStart = 0
    /// NA-47: the Mac's default sources and first-run key. Shown once; a later withdrawal does not bring the step back.
    static let defaultSources = ["documents", "finance", "health", "calendar", "notes"]
    static let defaultSourcesGrantedKey = "atlas.native.defaultSourcesGranted"
    @Published private(set) var isFirstRun = !UserDefaults.standard.bool(forKey: MobileState.defaultSourcesGrantedKey)
    @Published private(set) var firstRunNotice: String?

    /// Set once this phone is paired (NA-62); nil means the pairing screen is shown.
    @Published private(set) var session: MobileSession?
    private var workEpoch: UInt64 = 0
    private var handoffEpoch: UInt64 = 0
    private var citationEpoch: UInt64 = 0
    private var foreground = true
    private var reconnecting = false
    @Published private(set) var controlled: HandoffControlResult?
    @Published private(set) var sharedFollowUp: String?

    init(session: MobileSession? = nil) {
        self.session = session
        // NA-21: the Ask field works with the default sources (this phone's permitted ceiling) from the start.
        self.selectedSources = Set(session?.allowedSources ?? [])
    }

    var allowedSources: [String] { session?.allowedSources.sorted() ?? [] }
    var isAuthorized: Bool { linkState == .authorized && foreground }
    var currentTurns: ArraySlice<MobileTurn> { turns.dropFirst(currentConversationStart) }
    /// NA-22: questions from earlier conversations in this session, newest first, for "Pick up where you left off".
    var priorTurns: [MobileTurn] { Array(turns.prefix(currentConversationStart).reversed().prefix(3)) }
    var unresolvedTurn: MobileTurn? { turns.last(where: { $0.pending }) }
    /// NA-21, NA-73: Ask is always available; with no source it replies without calling the Core, so only a Core call needs the link.
    var canSend: Bool {
        !isSubmitting && !isLooking && unresolvedTurn == nil && (attachment == nil || photoSeen != nil)
            && (photoSeen != nil || !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            && draft.unicodeScalars.count <= 4000
            && (selectedSources.isEmpty || (isAuthorized && selectedSources.isSubset(of: Set(allowedSources))))
    }
    var hasConnectionInput: Bool { session != nil }
    /// The shared signed client for the paired role. Domain screens use it; the Core decides what it returns.
    var nativeClient: NativeCoreClient? { session?.client }

    /// NA-62: pair once with the code shown on the Mac. Nothing is kept unless the Core proves its key; the phone's key goes to the Keychain.
    func pair(invite: String, label: String) async throws {
        guard session == nil else { return }
        let enrolment = try await Task.detached(priority: .userInitiated) {
            try DevicePairing.pair(inviteText: invite, label: label)
        }.value
        guard let paired = PairedMac.session(from: enrolment) else { throw AtlasError.local("invite") }
        try PairedMac.save(enrolment)
        session = paired
        linkState = .unavailable
        await refreshConnection()
    }

    /// NA-62: removes this phone's pairing and everything it displayed from the Mac.
    func forgetPairing() {
        PairedMac.forget()
        session = nil
        turns = []
        handoffs = nil
        purgeAnswerCache()
        linkState = .unavailable
        handoffNotice = nil
    }

    func changeSource(_ source: String, include: Bool) {
        guard allowedSources.contains(source) else { return }
        if include { selectedSources.insert(source) } else { selectedSources.remove(source) }
    }

    /// NA-47: one consent step through the existing allowSources route; the Core keeps the grant until it is withdrawn.
    func allowDefaultSources() async {
        guard isAuthorized, isFirstRun, let client = nativeClient else { return }
        do {
            _ = try await client.allowSources(Self.defaultSources)
            UserDefaults.standard.set(true, forKey: Self.defaultSourcesGrantedKey)
            isFirstRun = false
            firstRunNotice = nil
        } catch {
            firstRunNotice = errorMessage(error)
        }
    }

    /// Stages a picture or file. A picture is looked at at once, on this iPhone.
    func attach(_ picked: MobileAttachment) {
        attachment = picked
        attachmentNotice = nil
        guard picked.isImage else {
            attachmentNotice = "Only a photo can be asked about here."
            return
        }
        isLooking = true
        Task {
            let seen = await PhotoLook.describe(picked.data)
            guard attachment?.data == picked.data else { return }
            isLooking = false
            photoSeen = seen
            if seen == nil { attachmentNotice = "Nothing could be recognised in this photo. Try a closer or sharper one." }
        }
    }

    func newChat() {
        guard unresolvedTurn == nil, !isSubmitting else { return }
        currentConversationStart = turns.count
        sharedFollowUp = nil
        draft = ""
        temporary = false
        attachment = nil
        attachmentNotice = nil
        clearCitation()
    }

    func refreshConnection() async {
        guard foreground, let session else { linkState = .unavailable; return }
        handoffEpoch &+= 1
        let epoch = handoffEpoch
        handoffs = nil
        handoffAnswer = nil
        handoffExpiry = nil
        isReadingHandoff = false
        handoffNotice = nil
        linkState = .checking
        do {
            let result = try await session.client.handoffs()
            guard foreground, handoffEpoch == epoch else { return }
            handoffs = result
            linkState = .authorized
            await enforceCacheRuling(session)
        } catch {
            guard handoffEpoch == epoch else { return }
            invalidateDisplays(reason: errorMessage(error))
        }
    }

    /// UC-033: after a verified link is lost, read again a few times before saying disconnected. Reads only.
    private func reconnect() async {
        guard !reconnecting else { return }
        reconnecting = true
        defer { reconnecting = false }
        for attempt in 1...5 {
            guard foreground, let session else { return }
            linkState = .reconnecting
            try? await Task.sleep(nanoseconds: UInt64(attempt) * 1_000_000_000)
            if let result = try? await session.client.handoffs() {
                guard foreground else { return }
                handoffs = result
                linkState = .authorized
                return
            }
        }
        linkState = .failed("Disconnected from the private Core.")
    }

    /// UC-033: one operation on a task the owner shared with control. An approval names the digest of the payload just reviewed.
    func controlShared(_ taskID: String, _ operation: String, approvalID: String? = nil, digest: String? = nil) async {
        guard isAuthorized, let session else { return }
        do { controlled = try await session.client.controlShared(taskID, operation, approvalID: approvalID, digest: digest) }
        catch { controlled = nil; handoffNotice = errorMessage(error); invalidateIfConnectionLost(error) }
    }

    /// UC-033: the next question continues the conversation of a task the owner shared with control.
    func continueShared(_ taskID: String) {
        guard isAuthorized, handoffs?.handoffs.contains(where: { $0.taskId == taskID && $0.control == true }) == true else { return }
        newChat()
        sharedFollowUp = taskID
    }

    /// Settings (Routing): the paired Core's model choice is set to the routed model before the question goes, through the existing
    /// model-choice route. Auto sends "auto". A refused change leaves the Core's current choice in place.
    private func applyRouting() async {
        guard let client = nativeClient else { return }
        let target = AtlasPreferences.routedModel(for: AtlasPreferences.routing)
        let current = try? await client.modelChoice()
        if current?.choice != target { _ = try? await client.chooseModel(target) }
    }

    /// "Internet for answers": reads the Core's owner switch (the same value as the Mac and the website). Nil when it cannot be read here.
    func loadInternetForAnswers() async {
        guard let client = nativeClient else { internetForAnswers = nil; return }
        internetForAnswers = try? await client.internetForAnswers()
    }

    /// Sets the Core's owner switch and keeps the value the Core saved. A refused change keeps the last value the Core reported.
    func setInternetForAnswers(_ on: Bool) async {
        guard let client = nativeClient else { return }
        do { internetForAnswers = try await client.setInternetForAnswers(on) }
        catch { internetForAnswers = try? await client.internetForAnswers() }
    }

    /// Retain the same typed payload/key if a connection is interrupted. Never
    /// duplicate an uncertain request using a new idempotency key.
    func send() async {
        guard canSend else { return }
        let written = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        let text = written.isEmpty ? "What is in this photo?" : written
        if selectedSources.isEmpty {
            // NA-73: no source is connected, so the reply is local and the Core is not called.
            let request = TaskRequest(objective: text, sourceScope: [], followUpOf: nil, temporary: temporary)
            turns.append(MobileTurn(id: UUID(), request: request, task: nil, answer: nil,
                                    issue: "No source is connected yet.", abandoned: true))
            draft = ""
            return
        }
        await applyRouting()
        let prior: String?
        if let latest = currentTurns.last?.task, latest.state.hasAnswer { prior = latest.taskId }
        else { prior = nil }
        let request = TaskRequest(objective: text, sourceScope: selectedSources.sorted(), followUpOf: sharedFollowUp ?? prior, temporary: temporary, photo: photoSeen)
        let picture = attachment?.thumbnail
        sharedFollowUp = nil
        let id = UUID()
        turns.append(MobileTurn(id: id, request: request, task: nil, answer: nil, issue: nil, picture: picture))
        draft = ""
        attachment = nil
        await submit(id)
    }

    func retryUnconfirmed(_ id: UUID) async {
        guard isAuthorized, !isSubmitting, let turn = turn(id), turn.task == nil, !turn.abandoned else { return }
        await submit(id)
    }

    func leaveUnconfirmed(_ id: UUID) {
        guard !isSubmitting, turn(id)?.task == nil else { return }
        update(id) {
            $0.abandoned = true
            $0.issue = "Left unconfirmed. The Core may have received it; no cancellation was sent."
        }
    }

    private func submit(_ id: UUID) async {
        guard foreground, isAuthorized, let session, let current = turn(id), current.task == nil, !isSubmitting else { return }
        workEpoch &+= 1
        let epoch = workEpoch
        isSubmitting = true
        update(id) { $0.issue = nil }
        do {
            let accepted = try await session.client.submit(current.request)
            // Even if we went to the background, keep only the opaque receipt
            // so that no second submission is needed on return.
            update(id) { $0.task = accepted }
            isSubmitting = false
            guard foreground, isAuthorized, workEpoch == epoch else { return }
            await monitor(id, epoch: epoch)
        } catch {
            isSubmitting = false
            update(id) { $0.issue = errorMessage(error) }
            guard foreground, isAuthorized, workEpoch == epoch else { return }
            invalidateIfConnectionLost(error)
        }
    }

    func refreshTask(_ id: UUID) async {
        guard foreground, isAuthorized, turn(id)?.taskID != nil else { return }
        workEpoch &+= 1
        await monitor(id, epoch: workEpoch)
    }

    /// Reads the partial_answer events written since the last one seen and adds their text in order.
    private func refreshDraft(_ id: UUID, taskID: String, client: NativeCoreClient) async {
        if let steps = try? await client.work(taskID) { update(id) { $0.work = steps } }
        guard let after = turn(id)?.streamed.seq, turn(id)?.answer == nil else { return }
        guard let events = try? await client.partialAnswerEvents(taskID, after: after), !events.isEmpty else { return }
        update(id) { $0.streamed.apply(events) }
    }

    private func monitor(_ id: UUID, epoch: UInt64) async {
        guard let session, let taskID = turn(id)?.taskID else { return }
        // Bounded foreground polling of an existing task, not new tasks or
        // background work. Report the Core's real phase; do not fabricate ETA.
        for _ in 0..<20 {
            guard foreground, isAuthorized, workEpoch == epoch, !Task.isCancelled else { return }
            do {
                let current = try await session.client.task(taskID)
                guard foreground, isAuthorized, workEpoch == epoch else { return }
                update(id) { $0.task = current; $0.issue = nil; $0.answer = nil }
                if !current.state.terminal, !current.state.hasAnswer {
                    await refreshDraft(id, taskID: taskID, client: session.client)
                }
                if current.state.hasAnswer {
                    let answer = try await session.client.answer(taskID)
                    guard foreground, isAuthorized, workEpoch == epoch else { return }
                    update(id) { $0.answer = answer }
                    return
                }
                if current.state.terminal { return }
                try await Task.sleep(nanoseconds: 1_000_000_000)
            } catch is CancellationError { return }
            catch {
                guard foreground, isAuthorized, workEpoch == epoch else { return }
                update(id) { $0.answer = nil; $0.issue = errorMessage(error) }
                invalidateIfConnectionLost(error)
                return
            }
        }
        update(id) { $0.issue = "Still waiting for the Core. You can refresh or ask it to stop." }
    }

    /// Only tasks submitted on this device are stoppable. Shared handoffs are
    /// read-only and never pass through this method.
    func stop(_ id: UUID) async {
        guard foreground, isAuthorized, let session, let own = turn(id), own.pending, let taskID = own.taskID else { return }
        workEpoch &+= 1
        let epoch = workEpoch
        do {
            let result = try await session.client.cancel(taskID)
            guard foreground, isAuthorized, workEpoch == epoch else { return }
            update(id) { $0.task = result; $0.answer = nil; $0.issue = nil }
            if !result.state.terminal { await monitor(id, epoch: epoch) }
        } catch {
            guard foreground, isAuthorized, workEpoch == epoch else { return }
            update(id) { $0.issue = errorMessage(error) }
            invalidateIfConnectionLost(error)
        }
    }

    func openHandoff(_ taskID: String) async {
        guard isAuthorized, let session,
              let entry = handoffs?.handoffs.first(where: { $0.taskId == taskID }),
              let expiry = timestamp(entry.expiresAt), expiry > Date() else {
            handoffAnswer = nil; handoffExpiry = nil
            handoffNotice = "This share expired or is no longer available."; return
        }
        handoffEpoch &+= 1
        let epoch = handoffEpoch
        handoffAnswer = nil
        handoffExpiry = nil
        handoffNotice = nil
        isReadingHandoff = true
        defer { if epoch == handoffEpoch { isReadingHandoff = false } }
        let continuity = ContinuitySession(core: session.client, selection: .readOnlyHandoff(taskID: taskID, expiresAt: entry.expiresAt))
        let snapshot = await continuity.resume()
        guard foreground, isAuthorized, epoch == handoffEpoch else { return }
        guard snapshot.freshness == .current, Date() < expiry else {
            handoffNotice = "The shared task is no longer current or available."
            return
        }
        handoffAnswer = snapshot
        handoffExpiry = expiry
    }

    func closeHandoff() {
        handoffEpoch &+= 1
        handoffAnswer = nil
        handoffExpiry = nil
        handoffNotice = nil
        isReadingHandoff = false
    }

    func openCitation(_ id: UUID, index: Int) async {
        guard isAuthorized, let session, let own = turn(id), let taskID = own.taskID,
              let citations = own.answer?.citations, citations.indices.contains(index) else { return }
        citationEpoch &+= 1
        let epoch = citationEpoch
        citationText = nil
        citationNotice = "Checking the cited source…"
        do {
            let result = try await session.client.passage(taskID: taskID, index: index)
            guard foreground, citationEpoch == epoch else { return }
            citationText = result.text
            citationNotice = nil
        } catch {
            guard citationEpoch == epoch else { return }
            citationNotice = errorMessage(error)
            invalidateIfConnectionLost(error)
        }
    }

    func clearCitation() {
        citationEpoch &+= 1
        citationText = nil
        citationNotice = nil
    }

    /// No local answer/history cache or background remote polling. The system
    /// switcher is obscured by the view, and answers are re-read when needed.
    func pauseForeground() {
        foreground = false
        workEpoch &+= 1
        handoffEpoch &+= 1
        closeHandoff()
        handoffs = nil
        clearCitation()
        for index in turns.indices { turns[index].answer = nil }
    }

    func resumeForeground() async {
        foreground = true
        await refreshConnection()
        if isAuthorized, let id = unresolvedTurn?.id, turn(id)?.taskID != nil {
            await refreshTask(id)
        } else if isAuthorized, let last = currentTurns.last, last.task?.state.hasAnswer == true {
            await refreshTask(last.id)
        }
    }

    private func invalidateIfConnectionLost(_ error: Error) {
        if let native = error as? NativeCoreError,
           [.unavailable, .permission, .unsupportedVersion].contains(native) {
            invalidateDisplays(reason: errorMessage(error))
            if native == .unavailable { Task { await reconnect() } }
        }
    }

    private func invalidateDisplays(reason: String) {
        linkState = .failed(reason)
        controlled = nil
        workEpoch &+= 1
        handoffEpoch &+= 1
        handoffs = nil
        handoffAnswer = nil
        handoffExpiry = nil
        isReadingHandoff = false
        handoffNotice = reason
        purgeAnswerCache()
    }

    /// UC-L16: read the Core's cache ruling for this device and act on it. A refused (revoked) device purges. A reply with no ruling purges.
    /// An unreachable Core keeps the last ruling, whose expiry still applies on this device's clock.
    private func enforceCacheRuling(_ session: MobileSession) async {
        do {
            cacheRuling = try await session.client.deviceCacheRuling()
        } catch NativeCoreError.permission {
            cacheRuling = nil
        } catch {
            // Unreachable: keep the last ruling. Nothing new is learned, so nothing new is kept.
        }
        switch cacheRuling?.outcome() ?? .purge(reason: "no_ruling") {
        case .purge:
            cacheRuling = nil
            handoffs = nil  // the shared-task list is cached content too; a kept ruling leaves it in place
        case .keep: break  // kept own-record domains are not held on iOS, so there is nothing to keep
        }
        purgeAnswerCache()
    }

    /// UC-L16: this device keeps no answer, citation or open handoff snapshot past a ruling. Answers are never an own-record domain, so no ruling keeps them.
    private func purgeAnswerCache() {
        handoffAnswer = nil
        handoffExpiry = nil
        controlled = nil
        clearCitation()
        for index in turns.indices { turns[index].answer = nil }
    }

    private func turn(_ id: UUID) -> MobileTurn? { turns.first { $0.id == id } }
    private func update(_ id: UUID, _ change: (inout MobileTurn) -> Void) {
        guard let index = turns.firstIndex(where: { $0.id == id }) else { return }
        change(&turns[index])
    }
    private func errorMessage(_ error: Error) -> String {
        (error as? NativeCoreError)?.errorDescription ?? "The paired Core did not confirm this request."
    }
}
