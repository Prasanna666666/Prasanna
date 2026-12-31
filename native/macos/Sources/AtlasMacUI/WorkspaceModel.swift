import AtlasMacClient
import SwiftUI

@MainActor
final class WorkspaceModel: ObservableObject {
    /// The only sidebar destinations, in sidebar order.
    enum Destination: String, CaseIterable, Identifiable, Hashable {
        case home = "Home", today = "Today", photos = "Photos", documents = "Documents", mail = "Mail", health = "Health",
             travel = "Travel", finance = "Finance", energy = "Home & Energy", investments = "Investments",
             activity = "Activity", settings = "Settings"
        var id: String { rawValue }
        /// The sidebar name: Home is the Chat destination, Finance is Money, Settings is Me, as on the phone tabs.
        var sidebarTitle: String {
            switch self {
            case .home: return "Chat"
            case .finance: return "Money"
            case .settings: return "Me"
            default: return rawValue
            }
        }
        var icon: String {
            switch self {
            case .home: return "house"
            case .today: return "sun.max"
            case .photos: return "photo.on.rectangle"
            case .documents: return "doc.text"
            case .mail: return "envelope"
            case .health: return "heart"
            case .travel: return "airplane"
            case .finance: return "chart.line.uptrend.xyaxis"
            case .energy: return "bolt"
            case .investments: return "chart.pie"
            case .activity: return "list.bullet"
            case .settings: return "gearshape"
            }
        }

        /// Each navigation icon uses the same territory hue as the website's sidebar, in the current appearance.
        func railTint(dark: Bool) -> Color {
            switch self {
            case .photos: return PageTheme.of(.photos, dark: dark).tint
            case .documents: return PageTheme.of(.documents, dark: dark).tint
            case .health: return PageTheme.of(.health, dark: dark).tint
            case .travel: return PageTheme.of(.travel, dark: dark).tint
            case .finance, .investments: return PageTheme.of(.money, dark: dark).tint
            case .energy: return PageTheme.of(.energy, dark: dark).tint
            case .home, .today, .mail, .activity, .settings: return AtlasStyle.accent
            }
        }
    }
    struct Turn: Identifiable {
        let taskID: String; let question: String; var state: TaskPhase; var answer: AnswerEnvelope?
        let temporary: Bool
        var freshness: ContinuityFreshness = .current
        /// The answer as the Core streams it (partial_answer events), shown as the answer until the final one replaces it.
        var streamed = StreamedAnswer()
        /// What the Core has done for this question so far, for the one closed line above the reply.
        var work: TaskWork?
        var id: String { taskID }
    }
    struct Passage: Identifiable {
        let id = UUID(); let source: String; let version: String; let text: String
    }

    @Published var destination: Destination = WorkspaceModel.startDestination
    /// The Settings "Open on" choice. Chat is the Home screen, where Ask and the conversation live.
    static var startDestination: Destination { AtlasPreferences.startScreen == .today ? .today : .home }
    @Published var draft = ""
    @Published var selectedSources: Set<String> = []
    @Published private(set) var allowedSources: [String] = []
    @Published private(set) var modelChoice: ModelChoice?
    @Published private(set) var internetForAnswers: Bool?
    @Published private(set) var storage: StorageStatus?
    @Published private(set) var backup: BackupState?
    @Published private(set) var backingUp = false
    @Published private(set) var sourceUpdates: [SourceUpdate] = []
    @Published var temporary = false
    @Published private(set) var turns: [Turn] = []
    @Published private(set) var learningFeedbackSubmitted: Set<String> = []
    @Published private(set) var learningRecommendation: LearningRecommendation?
    @Published private(set) var activeTaskID: String?
    @Published private(set) var submitting = false
    @Published private(set) var waitingForRetry = false
    /// Set when the status of a running task is no longer being read; the chat then offers Resume.
    @Published private(set) var monitoringStopped = false
    @Published private(set) var modelChanging = false
    @Published private(set) var connected = false
    @Published var message: String?
    @Published private(set) var consentDebug = ""
    @Published private(set) var briefing: Briefing?
    /// The Core's pages, one entry per page the screen has loaded (GET /v1/pages/{page}).
    @Published private(set) var pages: [CorePage: PageSurface] = [:]
    @Published private(set) var pageUpdatedAt: [CorePage: Date] = [:]
    /// Why the last load of a page failed. The page already on screen stays.
    @Published private(set) var pageNotices: [CorePage: String] = [:]
    @Published private(set) var history: ConversationList?
    @Published private(set) var approvals: PendingApprovalList?
    @Published private(set) var devices: DeviceList?
    @Published private(set) var sources: SourceList?
    @Published private(set) var desktop: DesktopSessionStatus?
    @Published private(set) var desktopWindows: DesktopWindowList?
    @Published private(set) var handoffBusy = false
    @Published var approvalReview: ApprovalReview?
    @Published var passage: Passage?
    @Published private(set) var update: UpdateStatus?
    @Published private(set) var updateBusy = false
    @Published private(set) var reviewBusy = false
    @Published private(set) var refreshing = false
    /// "Refresh now" in Settings. Kept apart from `refreshing` (the connection), which holds Ask back.
    @Published private(set) var updatingSources = false
    @Published private(set) var restartingCore = false
    /// "Connect iPhone": whether this Mac opens its private relay for a paired phone. Off unless the owner turned it on.
    @Published private(set) var phoneRelayOn = false
    /// Home weather line. Nil unless the Core reported values; errors stay silent (no message, no placeholder).
    @Published private(set) var weather: WeatherReport?
    @Published private(set) var portfolio: ConnectedPortfolio?
    @Published private(set) var mail: MailUseful?
    @Published private(set) var mailUpdatedAt: Date?
    @Published private(set) var library: LibraryResult?
    @Published private(set) var memories: MemoryList?
    @Published private(set) var memoryDeletionAudit: MemoryDeletionList?
    @Published private(set) var memorySourcePreview: MemorySourcePreview?
    /// The memory the source preview belongs to, so it is shown under that record only.
    @Published private(set) var memorySourcePreviewID: String?
    @Published private(set) var memoryDeleteOutcome: MemoryDeleteOutcome?
    @Published private(set) var memoryBusy = false
    @Published var documentQuery = ""
    @Published var query = ""
    @Published var historyView: HistoryView = .active

    private let core: NativeCoreClient?
    private var request: TaskRequest?
    private var monitor: Task<Void, Never>?
    private var lastConversationTask: String?
    private var continuity: ContinuitySession?

    init(connection: (any SignedOwnerCoreConnection)?) {
        core = connection.map { NativeCoreClient(connection: $0) }
        phoneRelayOn = CoreHost.phoneRelayOn?() ?? false
    }

    var hasConnection: Bool { core != nil }
    /// NA-48: Investments appear in the rail only when the Core reports data for them.
    var investmentsReported: Bool { connected && portfolio?.status == "reported" }
    /// The rail: every destination except Investments until the Core reports its data.
    var railDestinations: [Destination] {
        Destination.allCases.filter { $0 != .investments || investmentsReported }
    }
    var running: Bool { activeTaskID != nil }
    /// The question being sent, or not confirmed by the Core: it is shown in the chat before the Core answers.
    var pendingQuestion: String? { submitting || waitingForRetry ? request?.objective : nil }
    @Published private(set) var attachedPicture: URL?
    @Published private(set) var photoSeen: String?
    var canAsk: Bool {
        connected && !running && !submitting && !waitingForRetry && !modelChanging && !refreshing &&
        (attachedPicture == nil || photoSeen != nil) && modelChoice != nil && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
        draft.unicodeScalars.count <= 4000
    }

    /// NA-74: the model is Auto by default. One plain line when the Core cannot be asked, or reports no installed model; nil otherwise.
    var modelNotice: String? {
        guard connected else { return nil }
        guard let modelChoice else { return "Model not reachable. See Settings." }
        if let eligible = modelChoice.eligible, eligible.isEmpty { return "No local model is installed yet." }
        return nil
    }

    private func describe(_ error: Error) {
        // A reviewed item that changed is shown by the screen itself (it drops out on refresh), not as a banner.
        if (error as? NativeCoreError) == .changed { return }
        message = (error as? NativeCoreError)?.errorDescription ?? "The operation could not be completed."
    }

    func refreshConnection() async {
        guard let core, !refreshing else { return }
        refreshing = true
        defer { refreshing = false }
        let visible = turns.filter { $0.answer != nil }.map(\.taskID)
        for index in turns.indices { turns[index].answer = nil }
        passage = nil; briefing = nil; history = nil; approvals = nil; approvalReview = nil
        do {
            let consentNow = try await core.consent()
            connected = true; allowedSources = consentNow.allowedSources()
            // NA-47: any source the Core reports as allowed counts as "ever allowed", so Get Started never returns.
            if !allowedSources.isEmpty { UserDefaults.standard.set(true, forKey: Self.defaultSourcesGrantedKey) }
            consentDebug = "grants \(consentNow.grants.count), sources \(consentNow.sources.map { $0.sourceType + ":" + $0.osAccess }.joined(separator: " "))"
            selectedSources = Set(allowedSources)
        } catch {
            connected = false; allowedSources = []; selectedSources = []; modelChoice = nil; portfolio = nil
            await continuity?.markOffline()
            for index in turns.indices { turns[index].freshness = .offline }
            describe(error); return
        }
        // Re-read visible answers from the Core; withdrawn answers stay hidden.
        for id in visible {
            let found = try? await core.answer(id)
            if let index = turns.firstIndex(where: { $0.taskID == id }) { turns[index].answer = found }
        }
        do {
            modelChoice = try await core.modelChoice()
            // NA-74: Auto is the default until the owner picks another model; only when a local model is installed.
            if let choice = modelChoice, choice.choice != "auto", !ownerPickedModel,
               let eligible = choice.eligible, !eligible.isEmpty {
                _ = await setModel("auto")
            }
        } catch { modelChoice = nil; describe(error) }
        learningRecommendation = try? await core.learningRecommendation(workflow: "chat")
        await loadInternetForAnswers()
        await refreshPortfolio()
    }

    /// Keep the native app attached to its existing owner identity. A Core restart never creates a new enrolment.
    /// The lightweight signed consent read detects loss; a successful retry reloads model choice and visible work.
    func monitorConnection() async {
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(15))
            guard !Task.isCancelled, let core else { continue }
            do {
                _ = try await core.consent()
                if !connected {
                    await refreshConnection()
                    if connected && monitoringStopped { resumeStatus() }
                }
            } catch {
                guard connected else { continue }
                connected = false
                allowedSources = []
                selectedSources = []
                modelChoice = nil
                portfolio = nil
                await continuity?.markOffline()
                for index in turns.indices { turns[index].freshness = .offline }
                describe(error)
            }
        }
    }

    /// "Internet for answers": the Core's owner switch, shown on Settings and beside the Ask field. Nil when the Core cannot be asked.
    func loadInternetForAnswers() async {
        guard let core else { internetForAnswers = nil; return }
        internetForAnswers = try? await core.internetForAnswers()
    }

    /// Sets the Core's owner switch; the Core answers with the saved value. A refused change keeps the value the Core last reported.
    func setInternetForAnswers(_ on: Bool) async {
        guard let core else { return }
        do { internetForAnswers = try await core.setInternetForAnswers(on) }
        catch { internetForAnswers = try? await core.internetForAnswers(); describe(error) }
    }

    func loadStorage() async {
        guard let core else { storage = nil; return }
        storage = try? await core.storage()
    }

    /// UC-L15: expose the Core-verified backup state in Settings.
    func loadBackup() async {
        guard let core else { backup = nil; return }
        backup = try? await core.backup()
    }

    /// UC-L15: run one owner-requested backup and then read the Core-confirmed outcome.
    func runBackup() async {
        guard let core, !backingUp else { return }
        backingUp = true
        defer { backingUp = false }
        do {
            try await core.backUpNow()
            await loadBackup()
        } catch { describe(error) }
    }

    /// UC-L15: save only a folder explicitly selected through the system picker.
    func setBackupFolder(_ folder: URL) async {
        guard let core else { return }
        do {
            try await core.setBackupFolder(folder.path)
            await loadBackup()
        } catch { describe(error) }
    }

    func loadSourceUpdates() async {
        guard let core else { sourceUpdates = []; return }
        sourceUpdates = (try? await core.sourceUpdates())?.filter { $0.pace != nil || $0.watcherId == "documents" || $0.watcherId == "photos" } ?? []
    }

    /// SET-01: one global action refreshes eligible sources and every dashboard page.
    func refreshAll() async {
        guard let core, !updatingSources else { return }
        updatingSources = true
        defer { updatingSources = false }
        await loadSourceUpdates()
        let eligible = sourceUpdates
            .filter { ["mail", "notes", "documents", "photos"].contains($0.watcherId) && $0.state != "stopped" }
            .map(\.watcherId)
        for source in eligible {
            do { try await core.updateNow(source) } catch { describe(error) }
        }
        await loadSourceUpdates()
        for page in CorePage.allCases { await loadPage(page) }
        await loadMail()
    }

    /// UC-038: one source's switch for its morning update.
    func setMorningUpdate(_ source: String, _ on: Bool) async {
        guard let core else { return }
        do { try await core.pauseUpdates(source, !on) } catch { describe(error) }
        await loadSourceUpdates()
    }

    /// PHO-04: one switch of what is looked for in photos.
    func setLookFor(_ kind: String, in source: String, _ on: Bool) async {
        guard let core else { return }
        do { try await core.lookFor(kind, in: source, on) } catch { describe(error) }
        await loadSourceUpdates()
    }

    /// G-O18: the switch for reading the files attached to mail.
    func setReadAttachments(_ source: String, _ on: Bool) async {
        guard let core else { return }
        do { try await core.readAttachments(source, on) } catch { describe(error) }
        await loadSourceUpdates()
    }

    /// NA-74: the owner's own model pick, remembered so the Auto default never overrides it.
    private var ownerPickedModel: Bool { UserDefaults.standard.bool(forKey: Self.ownerPickedModelKey) }

    func chooseModel(_ id: String) async {
        if await setModel(id) { UserDefaults.standard.set(true, forKey: Self.ownerPickedModelKey) }
    }

    @discardableResult
    private func setModel(_ id: String) async -> Bool {
        guard let core, !modelChanging, !running else { return false }
        modelChanging = true; defer { modelChanging = false }
        do { modelChoice = try await core.chooseModel(id); return true }
        catch { modelChoice = try? await core.modelChoice(); describe(error); return false }
    }

    func newChat() {
        guard !running && !submitting && !waitingForRetry else { return }
        turns = []; lastConversationTask = nil; continuity = nil; draft = ""; passage = nil; temporary = false
        destination = .home; message = nil
    }

    /// UC-004 / DSK-02: `agent` asks the local model to work through the request in approved steps.
    /// The sources the first-run consent asks for. Granted through the Core's consent route with the owner's signed request, only after the owner's click.
    /// Only the Core's valid, non-account source types; the Core refuses the whole request if any name is unknown or account-bound.
    static let defaultSources = ["documents", "photos", "calendar", "notes", "mail", "finance", "health"]
    /// Set once any source has been allowed, so the first-run consent is asked only once (a withdrawal stays withdrawn).
    /// The app clears it when a new owner is enrolled.
    static let defaultSourcesGrantedKey = "atlas.native.defaultSourcesGranted"
    /// NA-74: set once the owner picks a model in Settings; until then Ask uses Auto.
    static let ownerPickedModelKey = "atlas.native.ownerPickedModel"

    /// NA-47: true only until a source has ever been allowed on this Mac. A later withdrawal does not bring Get Started back.
    /// A page's one next step: opens the screen where it is done, with optional Ask text ready in the composer.
    func openNextStep(_ destination: Destination, draft text: String? = nil) {
        if let text { draft = text }
        self.destination = destination
    }

    var isFirstRun: Bool { !UserDefaults.standard.bool(forKey: Self.defaultSourcesGrantedKey) }

    /// The one-time consent the owner gives on the first-run screen. Launching the app never grants anything by itself; later additions are
    /// made one source at a time in Settings. A source the owner disconnected stays off until the owner turns it on again.
    func allowDefaultSources() async {
        guard let core, !submitting else { return }
        // The Core refuses a whole consent request if any one source is not designable yet (Finance and Health wait for a
        // passed restore drill, G-O05). Ask for each default source on its own so documents is granted even while those wait.
        guard let off = try? await core.consent().disconnectedSources() else { return }
        var latest: [String]?
        var failure: Error?
        for source in Self.defaultSources where !allowedSources.contains(source) && !off.contains(source) {
            do { latest = try await core.allowSources([source]).allowedSources() } catch { failure = error }
        }
        if let latest { allowedSources = latest }
        selectedSources = Set(allowedSources)
        if !allowedSources.isEmpty { UserDefaults.standard.set(true, forKey: Self.defaultSourcesGrantedKey) }
        else if let failure { describe(failure) }
    }

    /// Settings: grant one more source. The Core keeps the grants already given and adds this one (owner consent route).
    func allowSource(_ source: String) async {
        guard let core, !submitting else { return }
        do {
            let state = try await core.allowSources(Array(Set(allowedSources + [source])).sorted())
            allowedSources = state.allowedSources()
            selectedSources = Set(allowedSources)
        } catch { describe(error) }
    }

    /// Settings (More): one row per source. If the Core does not answer, every known source shows as not connected.
    func loadSources() async {
        guard let core else { sources = .notConnected; return }
        do { sources = try await core.sources() } catch { sources = .notConnected; describe(error) }
    }

    /// Settings (More, Documents): the folder the owner chose in the system picker. The Core rescans it, then the list reloads.
    func setDocumentsFolder(_ folder: URL) async {
        guard let core else { return }
        do { try await core.setDocumentsFolder(folder.path) } catch { describe(error) }
        await loadSources()
    }

    /// Settings (More, mail row): the Google sign-in address the Mac opens in the browser. Nil when the Core refuses.
    func gmailSignInURL() async -> URL? {
        guard let core else { return nil }
        do { return try await core.beginGmailConnect() } catch { describe(error); return nil }
    }

    /// CHAT-03: a picture is looked at on this Mac; only the words found go with the question.
    func attach(_ file: URL?) async {
        attachedPicture = file; photoSeen = nil
        guard let file else { return }
        let seen = (try? Data(contentsOf: file)).map { data in Task { await PhotoLook.describe(data) } }
        let words = await seen?.value
        guard attachedPicture == file else { return }
        photoSeen = words
        if words == nil { attachedPicture = nil; message = "Nothing could be recognised in this picture." }
    }

    func ask(agent: Bool = false) async {
        // NA-73: with no granted source the reply is the plain line, checked before any Core call or model state.
        // The line is only for a Mac where the owner has revoked every source, not when a source is granted.
        if !running && !submitting && !waitingForRetry && !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
           allowedSources.isEmpty {
            message = "No source is connected yet."; return
        }
        guard canAsk else { return }
        agentRun = agent; agentPaused = false
        request = TaskRequest(objective: draft, sourceScope: selectedSources.sorted(),
                              followUpOf: lastConversationTask, temporary: temporary, agent: agent, photo: photoSeen)
        draft = ""; photoSeen = nil; attachedPicture = nil
        destination = .home
        await sendPending()
    }

    func retrySubmission() async {
        guard waitingForRetry, request != nil, !submitting else { return }
        await sendPending()
    }
    func abandonRetry() {
        guard waitingForRetry && !submitting else { return }
        if draft.isEmpty, let unsent = request?.objective { draft = unsent }
        request = nil; waitingForRetry = false
        message = "Discarded here. If the Core had already accepted the question, it is listed under Activity."
    }

    private func sendPending() async {
        guard let core, let request else { return }
        submitting = true; message = nil
        defer { submitting = false }
        do {
            let task = try await core.submit(request)
            waitingForRetry = false; self.request = nil
            if !turns.contains(where: { $0.taskID == task.taskId }) {
                turns.append(Turn(taskID: task.taskId, question: request.objective, state: task.state, answer: nil, temporary: request.temporary))
            }
            lastConversationTask = task.taskId; activeTaskID = task.taskId
            continuity = ContinuitySession(core: core, selection: .owned(taskID: task.taskId, conversationID: task.conversationId))
            watch(task.taskId)
        } catch {
            // A response may have been lost after submission. Preserve this
            // request including idempotency key and retry only by owner choice.
            waitingForRetry = true; describe(error)
        }
    }

    private func watch(_ taskID: String) {
        monitor?.cancel()
        monitoringStopped = false
        monitor = Task { [weak self] in
            guard let self else { return }
            await self.poll(taskID)
        }
    }

    private func apply(_ snapshot: ContinuitySnapshot) {
        guard let index = turns.firstIndex(where: { $0.taskID == snapshot.taskID }) else { return }
        turns[index].freshness = snapshot.freshness
        turns[index].answer = snapshot.answer
        if let phase = snapshot.phase { turns[index].state = phase }
    }

    /// Reads the partial_answer events written since the last one seen and adds their text in order.
    private func refreshDraft(_ taskID: String) async {
        if let core, let steps = try? await core.work(taskID), let index = turns.firstIndex(where: { $0.taskID == taskID }) {
            turns[index].work = steps
        }
        guard let core, let index = turns.firstIndex(where: { $0.taskID == taskID }), turns[index].answer == nil else { return }
        let after = turns[index].streamed.seq
        guard let events = try? await core.partialAnswerEvents(taskID, after: after), !events.isEmpty,
              let now = turns.firstIndex(where: { $0.taskID == taskID }), turns[now].answer == nil else { return }
        turns[now].streamed.apply(events)
    }

    private func poll(_ id: String) async {
        guard let continuity else { return }
        // A question may run for the whole of its budget; keep reading for that long and a little more.
        let deadline = Date().addingTimeInterval(TimeInterval(TaskRequest.Budget.ask.maxSeconds + 60))
        while Date() < deadline {
            guard !Task.isCancelled, activeTaskID == id else { return }
            if let index = turns.firstIndex(where: { $0.taskID == id }) {
                turns[index].freshness = .reconnecting; turns[index].answer = nil
            }
            let current = await continuity.resume()
            guard !Task.isCancelled, activeTaskID == id else { return }
            apply(current)
            guard current.freshness == .current else {
                message = current.freshness == .offline ? "Core offline. Resume to check the same task." :
                    "Current task information is unavailable. Resume to check the same task."
                monitoringStopped = true
                return
            }
            if current.phase?.terminal != true { await refreshDraft(id) }
            if current.phase?.terminal == true { activeTaskID = nil; return }
            do { try await Task.sleep(for: .seconds(1)) } catch { return }
        }
        message = "No result yet. Resume to keep checking the same task, or stop it."
        monitoringStopped = true
    }

    func resumeStatus() { if let id = activeTaskID { message = nil; watch(id) } }
    func cancelTask() async {
        guard let continuity, let id = activeTaskID else { return }
        monitor?.cancel()
        do {
            let current = try await continuity.requestStop()
            guard activeTaskID == id else { return }
            apply(current)
            message = current.phase?.terminal == true ? (current.phase?.title ?? "Stopped") : "Cancellation requested; waiting for the Core."
            watch(id)
        } catch { apply(await continuity.snapshot()); describe(error) }
    }

    @Published private(set) var agentPaused = false
    @Published private(set) var agentRun = false
    func setAgentPaused(_ paused: Bool) async {
        guard let core, let id = activeTaskID else { return }
        do { agentPaused = try await core.setAgentPaused(id, paused: paused).paused } catch { describe(error) }
    }

    @Published var reply = ""
    var waitingForReply: Bool { turns.contains { $0.taskID == activeTaskID && $0.state == .waitingForOwner } }
    func replyToAgentRun() async {
        guard let core, let id = activeTaskID, !reply.isEmpty else { return }
        do { try await core.replyToAgentRun(id, answer: reply); reply = ""; watch(id) } catch { describe(error) }
    }

    /// Record explicit feedback on a completed answer. Only the actual model route and rating leave this view.
    func recordLearningFeedback(taskID: String, answer: AnswerEnvelope, signal: String) async {
        guard let core, !learningFeedbackSubmitted.contains(taskID),
              let turn = turns.first(where: { $0.taskID == taskID }), !turn.temporary else { return }
        let strategy = Self.strategyName(answer.model?.modelId ?? "passages")
        do {
            _ = try await core.recordLearningFeedback(strategy: strategy, signal: signal)
            learningFeedbackSubmitted.insert(taskID)
            learningRecommendation = try? await core.learningRecommendation(workflow: "chat")
            message = "Thanks. Atlas will use this feedback to compare future approaches."
        } catch { describe(error) }
    }

    /// A model id in the form the learning store keeps strategies in (ids may hold ":" or "/"). Both sides of a comparison go through this.
    static func strategyName(_ modelID: String) -> String {
        var name = String(modelID.lowercased().map { $0.isASCII && ($0.isLetter || $0.isNumber || "_.-".contains($0)) ? $0 : "-" })
        name = String(name.prefix(48)).trimmingCharacters(in: CharacterSet(charactersIn: ".-"))
        if name.isEmpty || name.first?.isLetter != true { name = "model-" + String(name.prefix(42)) }
        return name
    }

    /// The installed model a recommendation names, or nil when it is not one that can be chosen.
    func modelID(for recommendation: LearningRecommendation) -> String? {
        modelChoice?.eligible?.first(where: { Self.strategyName($0.modelId) == recommendation.recommendedStrategy })?.modelId
    }

    /// The owner's explicit approval is required before a learned model route becomes the selected route.
    func applyLearningRecommendation() async {
        guard let recommendation = learningRecommendation, recommendation.advisoryOnly, recommendation.requiresOwnerApproval,
              let chosen = modelID(for: recommendation) else { return }
        await chooseModel(chosen)
    }

    func openSource(taskID: String, index: Int, citation: AnswerEnvelope.Citation) async {
        guard let core else { return }
        passage = nil
        do {
            let source = try await core.passage(taskID: taskID, index: index)
            passage = Passage(source: citation.evidence.sourceType, version: citation.evidence.versionSha256, text: source.text)
        } catch { describe(error) }
    }

    func refreshUpdate() async {
        guard let core else { return }
        do { update = try await core.updateStatus() } catch { update = nil; describe(error) }
    }
    func installUpdate(from folder: URL) async {
        await switchVersion { try await $0.installUpdate(folder: folder.path) }
    }
    func rollBackUpdate() async {
        await switchVersion { try await $0.rollBackUpdate() }
    }
    private func switchVersion(_ operation: (NativeCoreClient) async throws -> UpdateResult) async {
        guard let core, !updateBusy else { return }
        updateBusy = true
        defer { updateBusy = false }
        do {
            let result = try await operation(core)
            if let code = result.refused {
                message = "Nothing was changed: \(code.replacingOccurrences(of: "_", with: " "))."
            } else {
                message = "Version \(result.installed ?? "unknown") is selected. Quit and open Atlas again."
            }
        } catch { describe(error) }
        await refreshUpdate()
    }
    func refreshToday() async {
        guard let core else { return }; briefing = nil
        do { briefing = try await core.briefing() } catch { describe(error) }
    }
    /// Settings (More): stop the Core and start it again through its LaunchAgent. True when the Core answers afterwards.
    func restartCore() async -> Bool {
        guard let restart = CoreHost.restart else { return false }
        restartingCore = true; defer { restartingCore = false }
        let ok = await restart()
        await refreshConnection()
        return ok
    }

    /// Turning the switch restarts the Core, so the relay opens or closes at once.
    func setPhoneRelay(_ on: Bool) async {
        guard let change = CoreHost.setPhoneRelay, !restartingCore else { return }
        restartingCore = true
        let ok = await change(on)
        restartingCore = false
        phoneRelayOn = CoreHost.phoneRelayOn?() ?? false
        if !ok { message = "The Core did not restart. Press Try again." }
        await refreshConnection()
    }

    /// One page is one Core call. A failure keeps what is on screen and says so; false asks for an early retry.
    @discardableResult
    func loadPage(_ page: CorePage) async -> Bool {
        guard let core else { return false }
        let first = pages[page] == nil
        do {
            let surface = try await core.page(page)
            guard !Task.isCancelled else { return true }
            pageNotices[page] = nil
            withAnimation(.easeOut(duration: 0.25)) {
                pages[page] = surface
                pageUpdatedAt[page] = Date()
            }
            if first, page == .today { await LocalNotifier.announceToday(surface.insights) }
            return true
        } catch {
            if !Task.isCancelled { pageNotices[page] = (error as? NativeCoreError)?.errorDescription ?? "This page could not be loaded." }
            return false
        }
    }
    /// An open dashboard refreshes live evidence every five minutes; leaving the screen ends the polling task.
    func keepPage(_ page: CorePage) async {
        while !Task.isCancelled {
            let loaded = await loadPage(page)
            try? await Task.sleep(for: loaded ? .seconds(300) : .seconds(15))
        }
    }
    /// Home weather line. Skipped entirely when the Settings toggle is off; any error leaves no line.
    func refreshWeather() async {
        guard let core, AtlasPreferences.weatherLine else { weather = nil; return }
        weather = nil
        weather = try? await core.weather()
    }
    /// NA-48 probe. Errors are silent: the rail simply keeps Investments hidden.
    func refreshPortfolio() async {
        guard let core else { return }
        portfolio = try? await core.connectedPortfolio()
    }
    /// NA-42: searches the Core's documents for the owner's query (restored by the 27 Dec 2026 commit b53ce4fa; the search field is still in the Mac screen).
    func searchDocuments() async {
        guard let core else { return }
        let query = documentQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty, allowedSources.contains("documents") else { library = nil; return }
        do { library = try await core.librarySearch(query, scope: ["documents"]) }
        catch { library = nil; describe(error) }
    }
    /// Mail: the Core's live connector supplies current actionable facts; only kind, sender, date, amount and due day are kept.
    func loadMail() async {
        guard let core else { return }
        do {
            mail = try await core.usefulMail()
            mailUpdatedAt = Date()
        } catch { describe(error) }  // what was read before stays; "Updated at" says how old it is
    }
    /// While Mail is open, refresh its live Gmail evidence hourly; the 05:00 catch-up is separate recovery.
    func keepMail() async {
        while !Task.isCancelled {
            await loadMail()
            try? await Task.sleep(for: .seconds(3600))
        }
    }
    /// Memory is owner-only and always read from the Core; native clients never maintain a second memory store.
    func loadMemories(query: String = "") async {
        guard let core, !memoryBusy else { return }
        memoryBusy = true; defer { memoryBusy = false }
        do { memories = try await core.memories(query: query) } catch { memories = nil; describe(error) }
    }
    /// True when the Core saved it, so the field keeps the owner's text otherwise.
    func saveMemory(_ text: String) async -> Bool {
        guard let core, !memoryBusy else { return false }
        memoryBusy = true; defer { memoryBusy = false }
        do { _ = try await core.rememberMemory(text: text) }
        catch { describe(error); return false }
        do { memories = try await core.memories() } catch { describe(error) }
        return true
    }
    func correctMemory(_ record: MemoryRecord, text: String) async {
        guard let core, !memoryBusy else { return }
        memoryBusy = true; defer { memoryBusy = false }
        do { _ = try await core.correctMemory(record.memoryId, expectedVersion: record.version, text: text); memories = try await core.memories() }
        catch { describe(error) }
    }
    func updateMemoryExpiry(_ record: MemoryRecord, expiresAt: String?) async {
        guard let core, !memoryBusy else { return }
        memoryBusy = true; defer { memoryBusy = false }
        do { _ = try await core.setMemoryExpiry(record.memoryId, expectedVersion: record.version, expiresAt: expiresAt); memories = try await core.memories() }
        catch { describe(error) }
    }
    func inspectMemory(_ record: MemoryRecord) async {
        guard let core, !memoryBusy else { return }
        memoryBusy = true; defer { memoryBusy = false }; memorySourcePreview = nil; memorySourcePreviewID = record.memoryId
        do { memorySourcePreview = try await core.inspectMemorySource(record.memoryId, version: record.version) }
        catch { describe(error) }
    }
    func requestMemoryRemoval(_ record: MemoryRecord) async {
        guard let core, !memoryBusy else { return }
        memoryBusy = true; defer { memoryBusy = false }; memoryDeleteOutcome = nil
        do {
            memoryDeleteOutcome = try await core.requestMemoryDeletion([record.memoryId])
            memories = try await core.memories()
            memoryDeletionAudit = try? await core.memoryDeletionAudit()
        } catch { describe(error) }
    }
    func loadMemoryDeletionAudit() async {
        guard let core else { return }
        do { memoryDeletionAudit = try await core.memoryDeletionAudit() } catch { describe(error) }
    }

    func refreshHistory() async {
        guard let core else { return }; history = nil
        do { history = try await core.history(query: query, view: historyView) } catch { describe(error) }
    }
    func openHistory(_ entry: ConversationList.Entry) async {
        guard let core, !running, !submitting, !waitingForRetry else { return }
        turns = []; passage = nil; lastConversationTask = nil; continuity = nil; destination = .home
        do {
            let task = try await core.task(entry.taskId)
            lastConversationTask = task.taskId; temporary = task.temporary ?? false
            selectedSources = Set(task.sourceScope).intersection(allowedSources)
            var turn = Turn(taskID: task.taskId, question: entry.question, state: task.state, answer: nil, temporary: false)
            if task.state.hasAnswer && entry.answer == "ready" { turn.answer = try? await core.answer(task.taskId) }
            else if entry.answer == "withheld" { message = "The Core withheld this answer under current permissions." }
            turns = [turn]
            if !task.state.terminal {
                activeTaskID = task.taskId
                continuity = ContinuitySession(core: core, selection: .owned(taskID: task.taskId, conversationID: task.conversationId))
                watch(task.taskId)
            }
        } catch { describe(error) }
    }

    func refreshApprovals() async {
        guard let core else { return }; approvals = nil
        do {
            let list = try await core.pendingApprovals()
            approvals = list
            await LocalNotifier.announceApprovals(list.items)
        } catch { describe(error) }
    }
    func refreshDesktop() async {
        guard let core else { return }; desktop = nil; desktopWindows = nil
        do {
            let status = try await core.desktopSession()
            desktop = status
            if status.state == "off" || status.state == "expired" { desktopWindows = try await core.desktopWindows() }
        } catch { describe(error) }
    }
    func enableDesktop(_ window: DesktopWindowList.Window) async {
        guard let core else { return }
        do { desktop = try await core.enableDesktop([DesktopWindowChoice(app: window.app, window: window.title)], seconds: 300); desktopWindows = nil }
        catch { describe(error) }
    }
    func changeDesktop(_ action: String) async {
        guard let core else { return }
        do { desktop = try await core.changeDesktop(action) } catch { describe(error) }
    }

    func openApproval(_ entry: PendingApprovalList.Entry) async {
        guard let core, !reviewBusy else { return }
        reviewBusy = true; defer { reviewBusy = false }; approvalReview = nil
        do { approvalReview = try await core.review(entry) } catch { describe(error) }
    }
    func decideApproval(_ decision: ReviewDecision) async {
        guard let core, let current = approvalReview, !reviewBusy else { return }
        reviewBusy = true; defer { reviewBusy = false }
        do {
            let result = try await core.decide(current, decision)
            approvalReview = nil
            if result.granted && current.action == "memory.erase" {
                // Approving alone deletes nothing: the same deletion is sent again with this approval.
                let done = try await core.completeMemoryDeletion(current)
                memoryDeleteOutcome = nil; memorySourcePreview = nil
                memories = try? await core.memories()
                memoryDeletionAudit = try? await core.memoryDeletionAudit()
                message = done.deleted.isEmpty ? "Nothing was left to delete." : "Deleted for good, with every earlier version."
            } else {
                message = result.granted ? "Approval recorded for the exact request. No action was executed here."
                    : (result.declined == true ? "Request declined." : "This request was not granted.")
            }
            await refreshApprovals()
        } catch { approvalReview = nil; describe(error) }
    }

    func loadDevices() async {
        guard let core, !handoffBusy else { return }
        handoffBusy = true; defer { handoffBusy = false }; devices = nil
        do { devices = try await core.devices() } catch { describe(error) }
    }
    func shareTask(_ taskID: String, device: DeviceList.Device, control: Bool = false) async {
        guard let core, !handoffBusy, devices?.devices.contains(where: { $0.deviceId == device.deviceId && !$0.isRevoked }) == true else { return }
        handoffBusy = true; defer { handoffBusy = false }
        do {
            let shared = try await core.shareHandoff(taskID: taskID, deviceID: device.deviceId, control: control)
            message = "\(device.label) can \(control ? "read and control" : "read") this task until \(shared.expiresAt). No new question was run."
        } catch { describe(error) }
    }
    func revokeTaskHandoff(_ taskID: String) async {
        guard let core, !handoffBusy else { return }
        handoffBusy = true; defer { handoffBusy = false }
        do { try await core.revokeHandoff(taskID); message = "The Core removed device access to this task." }
        catch { describe(error) }
    }

}

/// Host hooks the Mac app sets at launch, so the UI never reaches into the app target: the Core's data folder (where core.log is kept)
/// and the restart of the Core's LaunchAgent.
public enum CoreHost {
    public static var dataFolder = ""
    public static var restart: (@MainActor () async -> Bool)?
    public static var phoneRelayOn: (@MainActor () -> Bool)?
    public static var setPhoneRelay: (@MainActor (Bool) async -> Bool)?
}
