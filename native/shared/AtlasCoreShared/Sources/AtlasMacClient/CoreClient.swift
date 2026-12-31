import Foundation

/// The host supplies its existing verified signed owner connection. This
/// client does not choose hosts/sockets, enrol devices, read keys, or change
/// authentication. Every request is an existing, exact API 1.1 route.
public protocol SignedAtlasCoreConnection: Sendable {
    func request(method: String, path: String, body: Data?) async throws -> SignedCoreReply
}
/// Historical Mac API name remains an alias; this does not assert owner privilege.
public typealias SignedOwnerCoreConnection = SignedAtlasCoreConnection

public enum CoreConnectionRole: Sendable, Equatable {
    case localOwner
    case pairedDevice(allowedSources: Set<String>)
}

public struct SignedCoreReply: Sendable {
    public let status: Int; public let apiVersion: String?; public let body: Data
    public init(status: Int, apiVersion: String?, body: Data) {
        self.status = status; self.apiVersion = apiVersion; self.body = body
    }
}
public enum NativeCoreError: LocalizedError, Equatable, Sendable {
    case unavailable, permission, unsupportedVersion, invalidResponse, changed, invalidInput, failed
    public var errorDescription: String? {
        switch self {
        case .unavailable: return "The private Core could not be reached. Check the existing connection."
        case .permission: return "This source or operation is not currently allowed."
        case .unsupportedVersion: return "Atlas needs a compatible Core connection."
        case .invalidResponse: return "Atlas could not verify the reply. Nothing is being assumed."
        case .changed: return "The reviewed item changed or is no longer available. Open it again."
        case .invalidInput: return "Choose valid input and a permitted source."
        case .failed: return "The Core could not complete this request. Check the task before retrying."
        }
    }
}
public enum ReviewDecision: Equatable, Sendable { case approve, decline }

/// A sync with no operations only reads the Core's cache ruling (UC-L16).
private struct EmptySyncQueue: Encodable {
    let ops: [String]
    init() { ops = [] }
}
private struct DeviceRevokeRequest: Encodable { let deviceId: String }
private struct LibrarySearchRequest: Encodable { let query: String; let scope: [String] }

public struct NativeCoreClient: Sendable {
    private let connection: any SignedAtlasCoreConnection
    public let role: CoreConnectionRole
    public init(connection: any SignedAtlasCoreConnection, role: CoreConnectionRole = .localOwner) {
        self.connection = connection; self.role = role
    }
    private func ownerOnly() throws { if role != .localOwner { throw NativeCoreError.permission } }
    private func pairedOnly() throws { if case .localOwner = role { throw NativeCoreError.permission } }
    private func wire(_ method: String, _ path: String, body: Data? = nil) async throws -> Data {
        let response: SignedCoreReply
        do { response = try await connection.request(method: method, path: path, body: body) }
        catch is CancellationError { throw CancellationError() }
        catch { throw NativeCoreError.unavailable }
        guard response.apiVersion == "1.1" else { throw NativeCoreError.unsupportedVersion }
        guard response.body.count <= 8_000_000 else { throw NativeCoreError.invalidResponse }
        switch response.status {
        case 200...299: return response.body
        case 401, 403: throw NativeCoreError.permission
        case 404, 409: throw NativeCoreError.changed
        case 426: throw NativeCoreError.unsupportedVersion
        default: throw NativeCoreError.failed
        }
    }
    private func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
        let decoder = JSONDecoder(); decoder.keyDecodingStrategy = .convertFromSnakeCase
        do { return try decoder.decode(type, from: data) } catch { throw NativeCoreError.invalidResponse }
    }
    private func encode<T: Encodable>(_ body: T) throws -> Data {
        let encoder = JSONEncoder(); encoder.keyEncodingStrategy = .convertToSnakeCase
        do { return try encoder.encode(body) } catch { throw NativeCoreError.invalidInput }
    }
    private func get<T: Decodable>(_ type: T.Type, _ path: String) async throws -> T {
        try decode(type, await wire("GET", path))
    }
    private func post<T: Decodable, B: Encodable>(_ type: T.Type, _ path: String, _ body: B) async throws -> T {
        try decode(type, await wire("POST", path, body: encode(body)))
    }
    private func opaque(_ value: String) throws -> String {
        guard value.range(of: "^[A-Za-z0-9_-]{8,64}$", options: .regularExpression) != nil else { throw NativeCoreError.invalidInput }
        return value
    }
    /// UC-L16: a paired device reads its cache ruling by syncing an empty queue. A revoked device is refused (403, `.permission`); the caller then purges.
    public func deviceCacheRuling() async throws -> DeviceCacheRuling? {
        try pairedOnly()
        return try await post(DeviceSyncReply.self, "/v1/sync", EmptySyncQueue()).cache
    }
    /// UC-L16: the owner revokes a device. The reply carries the ruling that now applies to that device's cache (a purge).
    public func revokeDevice(_ deviceID: String) async throws -> DeviceRevokeReply {
        try ownerOnly()
        return try await post(DeviceRevokeReply.self, "/v1/devices/revoke", DeviceRevokeRequest(deviceId: try opaque(deviceID)))
    }
    public func consent() async throws -> ConsentState { try ownerOnly(); return try await get(ConsentState.self, "/v1/consent") }
    /// Owner grants read access to the named source categories (one first-run choice; the Core keeps it until withdrawn).
    public func allowSources(_ sources: [String]) async throws -> ConsentState { try ownerOnly(); return try await post(ConsentState.self, "/v1/consent", ["sources": sources]) }
    /// Settings: withdraw one grant (DELETE /v1/consent/{grant_id}, the owner route). Returns the consent state after the change.
    public func revokeGrant(_ grantID: String) async throws -> ConsentState {
        try ownerOnly()
        return try decode(ConsentState.self, await wire("DELETE", "/v1/consent/\(try opaque(grantID))"))
    }
    public func modelChoice() async throws -> ModelChoice { try ownerOnly(); return try await get(ModelChoice.self, "/v1/model-choice") }
    public func chooseModel(_ id: String) async throws -> ModelChoice {
        let current = try await modelChoice()
        guard id == "auto" || current.eligible?.contains(where: { $0.modelId == id }) == true else { throw NativeCoreError.changed }
        return try await post(ModelChoice.self, "/v1/model-choice", ["choice": id])
    }
    /// UC-L24: free space and what Atlas holds (owner only).
    public func storage() async throws -> StorageStatus { try ownerOnly(); return try await get(StorageStatus.self, "/v1/storage") }
    /// How much of each source is read (owner only).
    public func indexOverview() async throws -> IndexOverview { try ownerOnly(); return try await get(IndexOverview.self, "/v1/index/status") }
    /// NOT-01: the kept notices and the switch of each kind (owner only).
    public func notices() async throws -> NoticeList { try ownerOnly(); return try await get(NoticeList.self, "/v1/notifications") }
    public func setNotice(_ category: String, _ on: Bool) async throws {
        try ownerOnly(); _ = try await wire("POST", "/v1/notifications/preferences", body: encode(NoticeSwitch(category: category, on: on)))
    }
    /// UC-L15: the last backup, a backup now, and its folder (owner only).
    public func backup() async throws -> BackupState { try ownerOnly(); return try await get(BackupState.self, "/v1/backup") }
    public func backUpNow() async throws { try ownerOnly(); _ = try await wire("POST", "/v1/backup/run", body: Data("{}".utf8)) }
    public func setBackupFolder(_ path: String) async throws {
        try ownerOnly(); _ = try await wire("POST", "/v1/backup/settings", body: encode(BackupFolder(destination: path)))
    }
    /// UC-038: when each source was last updated, and by what rule (owner only).
    public func sourceUpdates() async throws -> [SourceUpdate] { try ownerOnly(); return try await get(SourceUpdateList.self, "/v1/watchers").watchers }
    /// UC-038: look at one source once, now.
    public func updateNow(_ source: String) async throws {
        try ownerOnly(); _ = try await wire("POST", "/v1/watchers/settings", body: encode(UpdateNowRequest(watcherId: source)))
    }
    /// UC-038: stop or start one source's morning update.
    public func pauseUpdates(_ source: String, _ paused: Bool) async throws {
        try ownerOnly(); _ = try await wire("POST", "/v1/watchers/settings", body: encode(UpdatePauseRequest(watcherId: source, paused: paused)))
    }
    /// PHO-04: look for one kind of thing in photos, or stop.
    public func lookFor(_ kind: String, in source: String, _ on: Bool) async throws {
        try ownerOnly(); _ = try await wire("POST", "/v1/watchers/settings", body: encode(DetectsRequest(watcherId: source, detects: [kind: on])))
    }
    /// G-O18: read the files attached to mail with it, or stop.
    public func readAttachments(_ source: String, _ on: Bool) async throws {
        try ownerOnly(); _ = try await wire("POST", "/v1/watchers/settings", body: encode(ReadAttachmentsRequest(watcherId: source, readAttachments: on)))
    }
    /// "Internet for answers" (GET /v1/settings/public-research, owner only): the owner's switch, off by default.
    public func internetForAnswers() async throws -> Bool {
        try ownerOnly(); return try await get(PublicResearchState.self, "/v1/settings/public-research").chatInternet
    }
    /// Turns "Internet for answers" on or off (POST /v1/settings/public-research with chat_internet only, owner only).
    /// The Core saves it; the website and every app read the same value.
    public func setInternetForAnswers(_ on: Bool) async throws -> Bool {
        try ownerOnly()
        return try await post(PublicResearchState.self, "/v1/settings/public-research", ChatInternetRequest(chatInternet: on)).chatInternet
    }
    public func submit(_ request: TaskRequest) async throws -> TaskRecord {
        guard !request.objective.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              request.objective.unicodeScalars.count <= 4000, !request.sourceScope.isEmpty,
              Set(request.sourceScope).count == request.sourceScope.count else { throw NativeCoreError.invalidInput }
        _ = try opaque(request.idempotencyKey)
        if let prior = request.followUpOf { _ = try opaque(prior) }
        let allowed: Set<String>
        switch role {
        case .localOwner: allowed = Set(try await consent().allowedSources())
        case .pairedDevice(let selected):
            // Host-provided explicit ceiling, not a grant. Core still validates
            // the device policy and each source on every signed request.
            allowed = selected.intersection(["documents", "mail"])
        }
        guard Set(request.sourceScope).isSubset(of: allowed) else { throw NativeCoreError.permission }
        let accepted = try await post(TaskRecord.self, "/v1/tasks", request)
        _ = try opaque(accepted.taskId)
        guard accepted.idempotencyKey == request.idempotencyKey, Set(accepted.sourceScope) == Set(request.sourceScope) else { throw NativeCoreError.invalidResponse }
        return accepted
    }
    public func task(_ id: String) async throws -> TaskRecord {
        let requested = try opaque(id)
        let result = try await get(TaskRecord.self, "/v1/tasks/\(requested)")
        guard result.taskId == requested else { throw NativeCoreError.invalidResponse }
        return result
    }
    public func cancel(_ id: String) async throws -> TaskRecord {
        let requested = try opaque(id)
        let result = try decode(TaskRecord.self, await wire("POST", "/v1/tasks/\(requested)/cancel"))
        guard result.taskId == requested else { throw NativeCoreError.invalidResponse }
        return result
    }
    /// UC-004: pause or resume the owner's own agent run at its next step. The route takes no body.
    public func setAgentPaused(_ id: String, paused: Bool) async throws -> AgentRunState {
        try ownerOnly()
        let requested = try opaque(id)
        let reply: Data
        if paused { reply = try await wire("POST", "/v1/agent-runs/\(requested)/pause") }
        else { reply = try await wire("POST", "/v1/agent-runs/\(requested)/resume") }
        let result = try decode(AgentRunState.self, reply)
        guard result.taskId == requested else { throw NativeCoreError.invalidResponse }
        return result
    }
    /// UC-030: answer the one question a waiting agent run asked; the same run is queued again.
    public func replyToAgentRun(_ id: String, answer: String) async throws {
        try ownerOnly()
        let requested = try opaque(id)
        let body = try JSONEncoder().encode(["answer": answer])
        _ = try await wire("POST", "/v1/agent-runs/\(requested)/reply", body: body)
    }
    /// Record explicit owner feedback without sending the question, answer or source text.
    public func recordLearningFeedback(strategy: String, signal: String) async throws -> LearningFeedbackReceipt {
        try ownerOnly()
        guard strategy.range(of: "^[a-z][a-z0-9_.-]{0,47}$", options: .regularExpression) != nil,
              ["helpful", "unhelpful", "corrected"].contains(signal) else { throw NativeCoreError.invalidInput }
        return try await post(
            LearningFeedbackReceipt.self,
            "/v1/learning/feedback",
            LearningFeedbackRequest(workflow: "chat", strategy: strategy, signal: signal)
        )
    }
    /// Read the evidence-qualified recommendation; this never changes model routing or settings.
    public func learningRecommendation(workflow: String) async throws -> LearningRecommendation? {
        try ownerOnly()
        guard workflow.range(of: "^[a-z][a-z0-9_.-]{0,47}$", options: .regularExpression) != nil else { throw NativeCoreError.invalidInput }
        let result = try await get(LearningRecommendationEnvelope.self, "/v1/learning/recommendation?workflow=\(workflow)")
        return result.recommendation
    }

    public func answer(_ id: String) async throws -> AnswerEnvelope {
        let requested = try opaque(id)
        let answer = try await get(AnswerEnvelope.self, "/v1/tasks/\(requested)/answer")
        guard answer.taskId == requested else { throw NativeCoreError.invalidResponse }
        return answer
    }
    /// What a task has done so far: sources searched, items read, writing and checking (GET /v1/tasks/{id}/work, owner only).
    public func work(_ id: String) async throws -> TaskWork {
        return try await get(TaskWork.self, "/v1/tasks/\(try opaque(id))/work")
    }
    /// The `partial_answer` and `error` events of a task after sequence `after`. `follow=0` asks for what is written so far in one
    /// complete, signed reply; the caller polls again from the last `seq` it has seen.
    public func partialAnswerEvents(_ id: String, after: Int) async throws -> [PartialAnswerEvent] {
        let requested = try opaque(id)
        guard after >= 0 else { throw NativeCoreError.invalidInput }
        let body = try await wire("GET", "/v1/tasks/\(requested)/events?after=\(after)&follow=0")
        return parsePartialAnswerEvents(body, taskID: requested)
    }
    public func passage(taskID: String, index: Int) async throws -> SourcePassage {
        guard index >= 0 else { throw NativeCoreError.invalidInput }
        return try await get(SourcePassage.self, "/v1/tasks/\(opaque(taskID))/citations/\(index)")
    }
    public func history(query: String, view: HistoryView) async throws -> ConversationList {
        try ownerOnly()
        guard query.unicodeScalars.count <= 200, !query.unicodeScalars.contains(where: { $0.value < 32 }) else { throw NativeCoreError.invalidInput }
        return try await post(ConversationList.self, "/v1/conversations/search", ["query": query, "view": view.rawValue])
    }
    /// Memory Settings: one bounded page from the Core-owned memory store. Memory is never exposed to paired devices.
    public func memories(query: String = "", category: String? = nil, cursor: String? = nil) async throws -> MemoryList {
        try ownerOnly()
        guard query.unicodeScalars.count <= 200,
              !query.unicodeScalars.contains(where: { $0.value < 32 }),
              category == nil || ["preference", "goal", "priority", "commitment", "life_context"].contains(category!),
              cursor == nil || cursor!.range(of: "^mem-[a-f0-9]{16}:[a-f0-9]{64}$", options: .regularExpression) != nil
        else { throw NativeCoreError.invalidInput }
        return try await post(MemoryList.self, "/v1/memory/search",
                              MemorySearchRequest(query: query, settingsPage: true, category: category, cursor: cursor))
    }
    /// Remember only the owner's explicit words. Source citations use the Core's separately reviewed citation flow.
    public func rememberMemory(text: String, topic: String? = nil, category: String? = nil,
                               confidence: String = "confirmed", expiresAt: String? = nil) async throws -> MemoryRecord {
        try ownerOnly()
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              text.unicodeScalars.count <= 2000,
              !text.unicodeScalars.contains(where: { $0.value < 32 }),
              topic == nil || (topic!.unicodeScalars.count <= 120 && !topic!.isEmpty),
              category == nil || ["preference", "goal", "priority", "commitment", "life_context"].contains(category!),
              ["confirmed", "likely", "uncertain"].contains(confidence)
        else { throw NativeCoreError.invalidInput }
        return try await post(MemoryRecord.self, "/v1/memory/remember",
                              MemoryRememberRequest(text: text, topic: topic, category: category,
                                                    confidence: confidence, expiresAt: expiresAt))
    }
    /// Correct a fact at the exact version the owner reviewed; the Core retains the prior version in history.
    public func correctMemory(_ memoryID: String, expectedVersion: Int, text: String) async throws -> MemoryRecord {
        try ownerOnly()
        guard expectedVersion > 0, !text.isEmpty, text.unicodeScalars.count <= 2000,
              !text.unicodeScalars.contains(where: { $0.value < 32 }) else { throw NativeCoreError.invalidInput }
        return try await post(MemoryRecord.self, "/v1/memory/correct",
                              MemoryCorrectRequest(memoryId: opaque(memoryID), expectedVersion: expectedVersion, text: text))
    }
    /// Set or clear expiry at the exact reviewed version. Clearing sends JSON null, not an omitted field.
    public func setMemoryExpiry(_ memoryID: String, expectedVersion: Int, expiresAt: String?) async throws -> MemoryRecord {
        try ownerOnly()
        guard expectedVersion > 0 else { throw NativeCoreError.invalidInput }
        return try await post(MemoryRecord.self, "/v1/memory/expiry",
                              MemoryExpiryRequest(memoryId: opaque(memoryID), expectedVersion: expectedVersion, expiresAt: expiresAt))
    }
    /// Content-free deletion audit. Deleted text and prior values are never returned.
    public func memoryDeletionAudit(cursor: String? = nil) async throws -> MemoryDeletionList {
        try ownerOnly()
        if let cursor, cursor.range(of: "^[A-Za-z0-9._-]{8,120}$", options: .regularExpression) == nil {
            throw NativeCoreError.invalidInput
        }
        let path = cursor.map { "/v1/memory/deletions?cursor=\($0)" } ?? "/v1/memory/deletions"
        return try await get(MemoryDeletionList.self, path)
    }
    /// Inspect the original evidence for one exact memory version; the Core rechecks that the evidence is still current.
    public func inspectMemorySource(_ memoryID: String, version: Int) async throws -> MemorySourcePreview {
        try ownerOnly()
        guard version > 0 else { throw NativeCoreError.invalidInput }
        return try await post(MemorySourcePreview.self, "/v1/memory/source",
                              MemorySourceRequest(memoryId: opaque(memoryID), version: version))
    }
    /// Category-3 deletion always goes through the Core approval gateway. A needs_approval result does not delete anything.
    public func requestMemoryDeletion(_ memoryIDs: [String]) async throws -> MemoryDeleteOutcome {
        try ownerOnly()
        let ids = try memoryIDs.map { try opaque($0) }
        guard !ids.isEmpty, ids.count <= 100, Set(ids).count == ids.count else { throw NativeCoreError.invalidInput }
        return try await post(MemoryDeleteOutcome.self, "/v1/memory/delete", MemoryDeleteRequest(memoryIds: ids, review: nil, approvalId: nil))
    }
    /// Carries out a memory deletion the owner has just approved: exactly the ids and review that were shown, with that approval.
    /// The Core answers with a deletion receipt, not with the held outcome.
    public func completeMemoryDeletion(_ approved: ApprovalReview) async throws -> MemoryDeletionResult {
        try ownerOnly()
        guard approved.action == "memory.erase",
              let object = try? JSONSerialization.jsonObject(with: approved.raw) as? [String: Any],
              let outcome = object["outcome"] as? [String: Any], let payload = outcome["exact_payload"] as? [String: Any],
              let ids = payload["memory_ids"] as? [String], !ids.isEmpty else { throw NativeCoreError.invalidResponse }
        var review: MemoryDeletionReview?
        if let shown = payload["review"] {
            guard let fields = shown as? [String: String], let sourceID = fields["source_id"], let snapshot = fields["snapshot"]
            else { throw NativeCoreError.invalidResponse }
            review = MemoryDeletionReview(sourceId: sourceID, snapshot: snapshot)
        }
        return try await post(MemoryDeletionResult.self, "/v1/memory/delete",
                              MemoryDeleteRequest(memoryIds: ids, review: review, approvalId: approved.approvalId))
    }

    public func briefing() async throws -> Briefing { try ownerOnly(); return try await get(Briefing.self, "/v1/briefing") }
    /// Owner Finance summary (GET /v1/finance/summary, API 1.1). Computed by code; a denied source comes back as `state`.
    public func financeSummary() async throws -> FinanceSummary { try ownerOnly(); return try await get(FinanceSummary.self, "/v1/finance/summary") }
    /// Owner Health summary over all readings (GET /v1/health/summary, API 1.1). Computed by code.
    public func healthSummary() async throws -> HealthSummary { try ownerOnly(); return try await get(HealthSummary.self, "/v1/health/summary") }
    /// Owner photo timeline, metadata only (GET /v1/photos/timeline, API 1.1). A 404 means no photo source is configured.
    public func photoTimeline() async throws -> PhotoTimeline { try ownerOnly(); return try await get(PhotoTimeline.self, "/v1/photos/timeline") }
    /// Library search (POST /v1/library/search, API 1.1). The Core needs a non-empty query of at most 200 characters, no control characters, and an allowed scope.
    public func librarySearch(_ query: String, scope: [String]) async throws -> LibraryResult {
        try ownerOnly()
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.unicodeScalars.count <= 200, !trimmed.unicodeScalars.contains(where: { $0.value < 32 }),
              !scope.isEmpty, scope.count <= 12 else { throw NativeCoreError.invalidInput }
        return try await post(LibraryResult.self, "/v1/library/search", LibrarySearchRequest(query: trimmed, scope: scope))
    }
    /// NA-93: the document name list with no query (GET /v1/library/documents). The owner, or a paired device that may read Documents.
    public func documentList() async throws -> DocumentList {
        switch role {
        case .localOwner: break
        case .pairedDevice(let allowed): guard allowed.contains("documents") else { throw NativeCoreError.permission }
        }
        return try await get(DocumentList.self, "/v1/library/documents")
    }
    /// One of the apps' pages (GET /v1/pages/{page}, API 1.1). The Core gathers and combines the page; the reply is shown as sent.
    public func page(_ name: CorePage) async throws -> PageSurface {
        let reply = try await get(PageSurface.self, "/v1/pages/\(name.rawValue)")
        guard reply.page == name.rawValue else { throw NativeCoreError.invalidResponse }
        return reply
    }
    /// Weather for the Home quiet line (GET /v1/weather). The owner only; a non-configured reply carries no values.
    public func weather() async throws -> WeatherReport { try ownerOnly(); return try await get(WeatherReport.self, "/v1/weather") }
    /// Mail items to act on (GET /v1/mail/useful, owner only). `state` is `not_connected` until a mailbox is configured.
    public func usefulMail() async throws -> MailUseful { try ownerOnly(); return try await get(MailUseful.self, "/v1/mail/useful") }
    /// Home energy summary (GET /v1/home/energy). Computed by the Core; any status other than `available` means no data.
    public func homeEnergy() async throws -> HomeEnergy { try ownerOnly(); return try await get(HomeEnergy.self, "/v1/home/energy") }
    /// Connected investments (GET /v1/investments/connected). `status` says whether the Core reports data.
    public func connectedPortfolio() async throws -> ConnectedPortfolio { try ownerOnly(); return try await get(ConnectedPortfolio.self, "/v1/investments/connected") }
    public func pendingApprovals() async throws -> PendingApprovalList { try ownerOnly(); return try await get(PendingApprovalList.self, "/v1/actions/pending") }
    public func review(_ entry: PendingApprovalList.Entry, now: Date = Date()) async throws -> ApprovalReview {
        try ownerOnly(); return try await review(id: entry.approvalId, action: entry.action, now: now)
    }
    private func review(id: String, action: String, now: Date) async throws -> ApprovalReview {
        struct Envelope: Decodable {
            struct Outcome: Decodable { let status: String; let approvalId: String?; let approvalExpiresAt: String? }
            let action: String; let outcome: Outcome
        }
        struct Request: Encodable { let approvalId: String }
        guard id.range(of: "^[0-9a-f]{16}$", options: .regularExpression) != nil else { throw NativeCoreError.invalidInput }
        let raw = try await wire("POST", "/v1/actions/pending/review", body: encode(Request(approvalId: id)))
        let envelope = try decode(Envelope.self, raw)
        guard envelope.action == action, envelope.outcome.status == "needs_approval", envelope.outcome.approvalId == id,
              let expiry = envelope.outcome.approvalExpiresAt, let until = timestamp(expiry), until > now,
              let object = try? JSONSerialization.jsonObject(with: raw) as? [String: Any],
              let outcome = object["outcome"] as? [String: Any], outcome["exact_payload"] is [String: Any],
              let text = String(data: raw, encoding: .utf8) else { throw NativeCoreError.changed }
        return ApprovalReview(approvalId: id, action: action, expiresAt: expiry, responseText: text, raw: raw)
    }
    /// Called only from an explicit owner decision. Re-open exact current
    /// review before recording grant/decline. This never repeats an action.
    public func decide(_ previous: ApprovalReview, _ decision: ReviewDecision, now: Date = Date()) async throws -> ApprovalResult {
        try ownerOnly()
        let latest = try await review(id: previous.approvalId, action: previous.action, now: now)
        guard previous.raw == latest.raw else { throw NativeCoreError.changed }
        struct Request: Encodable { let approvalId: String; let decision: String? }
        return try await post(ApprovalResult.self, "/v1/actions/approve",
                              Request(approvalId: previous.approvalId, decision: decision == .decline ? "decline" : nil))
    }

    public func desktopSession() async throws -> DesktopSessionStatus {
        try ownerOnly(); return try await get(DesktopSessionStatus.self, "/v1/desktop/session")
    }
    public func desktopWindows() async throws -> DesktopWindowList {
        try ownerOnly(); return try await get(DesktopWindowList.self, "/v1/desktop/windows")
    }
    public func enableDesktop(_ windows: [DesktopWindowChoice], seconds: Int) async throws -> DesktopSessionStatus {
        try ownerOnly()
        guard (1...10).contains(windows.count), (1...3600).contains(seconds) else { throw NativeCoreError.invalidInput }
        struct Request: Encodable { let action: String; let windows: [DesktopWindowChoice]; let ttlSeconds: Int }
        return try await post(DesktopSessionStatus.self, "/v1/desktop/session", Request(action: "enable", windows: windows, ttlSeconds: seconds))
    }
    /// `action` is pause, resume or stop.
    public func changeDesktop(_ action: String) async throws -> DesktopSessionStatus {
        try ownerOnly()
        guard ["pause", "resume", "stop"].contains(action) else { throw NativeCoreError.invalidInput }
        return try await post(DesktopSessionStatus.self, "/v1/desktop/session", ["action": action])
    }

    public func handoffs() async throws -> HandoffList {
        try pairedOnly(); return try await get(HandoffList.self, "/v1/handoffs")
    }
    public func readHandoff(_ taskID: String) async throws -> HandoffRead {
        try pairedOnly()
        let id = try opaque(taskID)
        let result = try await post(HandoffRead.self, "/v1/handoffs/read", ["task_id": id])
        guard result.taskId == id else { throw NativeCoreError.invalidResponse }
        if let answer = result.answer {
            guard result.state.hasAnswer && answer.taskId == id else { throw NativeCoreError.invalidResponse }
        }
        return result
    }
    public func updateStatus() async throws -> UpdateStatus {
        try ownerOnly(); return try await get(UpdateStatus.self, "/v1/app/updates")
    }
    /// The Core verifies the signature, takes a verified backup and only then switches. This app only names the folder the owner chose.
    public func installUpdate(folder: String) async throws -> UpdateResult {
        try ownerOnly()
        guard folder.hasPrefix("/"), folder.unicodeScalars.count <= 1024 else { throw NativeCoreError.invalidInput }
        return try await post(UpdateResult.self, "/v1/app/updates/install", ["folder": folder])
    }
    public func rollBackUpdate() async throws -> UpdateResult {
        try ownerOnly()
        return try await post(UpdateResult.self, "/v1/app/updates/rollback", [String: String]())
    }
    /// UC-033: one operation on a task the owner shared with control. `digest` names exactly the reviewed payload.
    public func controlShared(_ taskID: String, _ operation: String, approvalID: String? = nil, digest: String? = nil) async throws -> HandoffControlResult {
        try pairedOnly()
        let id = try opaque(taskID)
        guard ["status", "stop", "pause", "resume", "review", "approve", "decline"].contains(operation) else { throw NativeCoreError.invalidInput }
        struct Request: Encodable { let taskId: String; let operation: String; let approvalId: String?; let digest: String? }
        let raw = try await wire("POST", "/v1/handoffs/control", body: encode(Request(taskId: id, operation: operation, approvalId: approvalID, digest: digest)))
        var result = try decode(HandoffControlResult.self, raw)
        guard result.taskId == id else { throw NativeCoreError.invalidResponse }
        if operation == "review" { result.reviewText = String(data: raw, encoding: .utf8) }
        return result
    }
    public func devices() async throws -> DeviceList {
        try ownerOnly(); return try await get(DeviceList.self, "/v1/devices")
    }
    /// Connector listing (GET /v1/connectors). The Core answers only the local owner.
    public func connectors() async throws -> ConnectorList {
        try ownerOnly(); return try await get(ConnectorList.self, "/v1/connectors")
    }
    /// Settings (More): one row per source (GET /v1/sources). The Core decides what each caller may see.
    public func sources() async throws -> SourceList {
        try await get(SourceList.self, "/v1/sources")
    }
    /// Settings (More, Documents): the owner's documents folder (POST /v1/index/documents-folder, owner only). The Core rescans it.
    /// The folder comes from the system folder picker, never from a text box.
    public func setDocumentsFolder(_ folder: String) async throws {
        try ownerOnly()
        struct Reply: Decodable {}
        _ = try await post(Reply.self, "/v1/index/documents-folder", ["folder": folder])
    }
    /// Settings: start the Gmail sign-in (POST /v1/provider-mail/gmail/begin, owner only). Returns the Google address to open in a browser.
    public func beginGmailConnect() async throws -> URL {
        try ownerOnly()
        struct Reply: Decodable { let authorizationUrl: String }
        let reply = try await post(Reply.self, "/v1/provider-mail/gmail/begin", [String: String]())
        guard let url = URL(string: reply.authorizationUrl), url.scheme == "https", url.host == "accounts.google.com" else {
            throw NativeCoreError.invalidResponse
        }
        return url
    }
    /// Settings: disconnect one connector (POST /v1/connectors/{id}/disconnect). Only lowercase connector ids are sent.
    public func disconnectConnector(_ connectorID: String) async throws {
        try ownerOnly()
        guard connectorID.range(of: "^[a-z_]{3,30}$", options: .regularExpression) != nil else { throw NativeCoreError.invalidInput }
        _ = try await wire("POST", "/v1/connectors/\(connectorID)/disconnect", body: encode([String: String]()))
    }
    /// Owner selects the specific enrolled paired device. Existing Core
    /// decides whether the task can be shared and for how long.
    public func shareHandoff(taskID: String, deviceID: String, control: Bool = false) async throws -> HandoffShared {
        try ownerOnly()
        let id = try opaque(taskID)
        guard deviceID.range(of: "^[A-Za-z0-9._-]{8,120}$", options: .regularExpression) != nil else {
            throw NativeCoreError.invalidInput
        }
        struct Share: Encodable { let taskId: String; let deviceId: String; let control: Bool }
        let result = try await post(HandoffShared.self, "/v1/handoffs/share", Share(taskId: id, deviceId: deviceID, control: control))
        guard result.taskId == id, timestamp(result.expiresAt) != nil else { throw NativeCoreError.invalidResponse }
        return result
    }
    public func revokeHandoff(_ taskID: String) async throws {
        try ownerOnly()
        let result = try await post(HandoffRevoked.self, "/v1/handoffs/revoke", ["task_id": opaque(taskID)])
        guard result.revoked else { throw NativeCoreError.invalidResponse }
    }

}
