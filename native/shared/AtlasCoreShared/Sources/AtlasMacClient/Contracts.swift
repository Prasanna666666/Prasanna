import Foundation

// Existing API 1.1 projections; this package creates no second library.
public enum TaskPhase: String, Codable, Equatable, Sendable {
    case requested, policyChecked = "policy_checked", queued, running, retrieved, drafted, verified
    case waitingForOwner = "waiting_for_owner"
    case completed, partiallyCompleted = "partially_completed", failed, cancelled, expired
    public var terminal: Bool { [.completed, .partiallyCompleted, .failed, .cancelled, .expired].contains(self) }
    public var hasAnswer: Bool { self == .completed || self == .partiallyCompleted }
    public var title: String { rawValue.replacingOccurrences(of: "_", with: " ").capitalized }
    /// One canonical, platform-neutral label for task progress across every client.
    public var lifecycleLabel: String {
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

public struct TaskRequest: Encodable, Sendable {
    public struct Budget: Encodable, Sendable {
        public let maxSeconds: Int; public let maxRetries: Int
        public static let ask = Budget(maxSeconds: 900, maxRetries: 1)
        /// UC-004: a planned agent run keeps its time across a restart of the Core.
        public static let agent = Budget(maxSeconds: 600, maxRetries: 2)
    }
    public let objective: String
    public let sourceScope: [String]
    public let idempotencyKey: String
    public let budget: Budget
    public let followUpOf: String?
    public let temporary: Bool
    /// What this device saw in the picture sent with the question (PhotoLook). Never the picture.
    public let photo: String?
    public init(objective: String, sourceScope: [String], idempotencyKey: String = UUID().uuidString, followUpOf: String? = nil, temporary: Bool = false, agent: Bool = false, photo: String? = nil) {
        self.objective = objective; self.sourceScope = sourceScope
        self.idempotencyKey = agent ? "agent-\(UUID().uuidString)" : idempotencyKey
        self.budget = agent ? .agent : .ask
        self.followUpOf = followUpOf; self.temporary = temporary; self.photo = photo
    }
}

public struct TaskRecord: Decodable, Sendable {
    public let taskId: String
    public let conversationId: String?
    public let idempotencyKey: String
    public let state: TaskPhase
    public let sourceScope: [String]
    public let temporary: Bool?
    public let cancelRequested: Bool
    public let outcome: String?
    public let nextStep: String?
}

public func timestamp(_ value: String) -> Date? {
    let parser = ISO8601DateFormatter()
    parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    if let date = parser.date(from: value) { return date }
    parser.formatOptions = [.withInternetDateTime]
    return parser.date(from: value)
}

public struct ConsentState: Decodable, Sendable {
    public struct Grant: Decodable, Sendable {
        public let grantId: String; public let sourceType: String; public let revoked: Bool; public let expiresAt: String?
    }
    public struct Source: Decodable, Sendable { public let sourceType: String; public let osAccess: String }
    public let grants: [Grant]
    public let sources: [Source]
    /// Sources the owner disconnected and has not turned on again: they are never asked for by default.
    public func disconnectedSources() -> Set<String> {
        Set(grants.filter(\.revoked).map(\.sourceType)).subtracting(grants.filter { !$0.revoked }.map(\.sourceType))
    }
    public func allowedSources(now: Date = Date()) -> [String] {
        let eligible = grants.filter {
            !$0.revoked && ($0.expiresAt == nil || (timestamp($0.expiresAt ?? "").map { $0 > now } ?? false))
        }
        let present = sources.filter { $0.osAccess == "granted" || $0.osAccess == "unknown" }
        return Set(eligible.map(\.sourceType)).intersection(present.map(\.sourceType)).sorted()
    }
}

public struct ModelDescriptor: Decodable, Sendable, Identifiable {
    public let modelId: String; public let runtime: String; public let role: String; public let routeReason: String?
    public var id: String { modelId }

    /// AUTO-01: which model answered and why it was the one, in plain words. The reason is the Core's own closed code.
    public func answeredBy(selection: String?) -> String {
        if selection == "owner" { return "Answered by \(modelId), your choice" }
        switch routeReason {
        case "primary_model": return "Answered by \(modelId), the everyday model"
        case "deep_model": return "Answered by \(modelId), the deeper model"
        case "fallback_model": return "Answered by \(modelId), because the first choice could not run"
        case "memory_fallback": return "Answered by \(modelId), because it fits in the free memory"
        default: return "Answered by \(modelId)"
        }
    }
}
public struct ModelChoice: Decodable, Sendable { public let choice: String; public let eligible: [ModelDescriptor]? }

/// Content-free owner feedback for the continuous learning ledger.
public struct LearningFeedbackRequest: Encodable, Sendable {
    public let workflow: String
    public let strategy: String
    public let signal: String
}
public struct LearningFeedbackReceipt: Decodable, Sendable {
    public let eventId: String
    public let recordedAt: String
}
public struct LearningRecommendation: Decodable, Sendable {
    public let workflow: String
    public let recommendedStrategy: String
    public let observations: Int
    public let confidenceFloor: Double?
    public let comparedWith: String
    public let advisoryOnly: Bool
    public let requiresOwnerApproval: Bool
}
public struct LearningRecommendationEnvelope: Decodable, Sendable {
    public let recommendation: LearningRecommendation?
}
/// One source's update state (UC-038). The owner triggers all eligible sources with the single Settings Refresh now action.
public struct SourceUpdate: Decodable, Sendable, Identifiable {
    public let watcherId: String; public let state: String; public let pace: String?; public let updating: Bool?; public let lastPollAt: String?
    public let attachments: Bool?; public let unopened: [UnopenedFile]?
    public let detects: [String: Bool]?
    public var id: String { watcherId }
}
public struct SourceUpdateList: Decodable, Sendable { public let watchers: [SourceUpdate] }
public struct UnopenedFile: Decodable, Sendable { public let name: String; public let reason: String }
struct DetectsRequest: Encodable { let watcherId: String; let detects: [String: Bool] }
struct ReadAttachmentsRequest: Encodable { let watcherId: String; let readAttachments: Bool }
struct UpdateNowRequest: Encodable { let watcherId: String; let updateNow = true }
struct UpdatePauseRequest: Encodable { let watcherId: String; let paused: Bool }
/// How much of each source is read (GET /v1/index/status): counts only.
public struct IndexOverview: Decodable, Sendable {
    public struct Row: Decodable, Sendable, Identifiable {
        public let sourceType: String; public let indexed: Int?; public let total: Int?
        public var id: String { sourceType }
        public var unread: Int { max(0, (total ?? 0) - (indexed ?? 0)) }
    }
    public let sources: [Row]
}
/// The Core's own notices and the switch of each kind (NOT-01). A kind that is off raises nothing on any of the owner's devices.
public struct NoticeList: Decodable, Sendable {
    public struct Notice: Decodable, Sendable, Identifiable { public let id: String; public let kind: String; public let state: String }
    public struct Category: Decodable, Sendable, Identifiable { public let category: String; public let on: Bool; public var id: String { category } }
    public let notifications: [Notice]; public let categories: [Category]

    /// The names of the website (core/tools/atlas_briefing_web.py CATEGORY_NAMES).
    public static let names: [String: String] = [
        "bill_due": "Bill due", "calendar_conflict": "Calendar conflict", "possible_duplicate": "Possible duplicate", "unusual_transaction": "Unusual spending",
        "briefing_ready": "Briefing ready", "source_changed": "Watched source changed", "storage_pressure": "Storage space", "place_reminder": "Place reminder",
        "approval_waiting": "Approval waiting", "trip_starting": "Trip starting",
    ]
}
struct NoticeSwitch: Encodable { let category: String; let on: Bool }
/// The last backup and where it goes (GET /v1/backup).
public struct BackupState: Decodable, Sendable { public let destination: String?; public let latestVerifiedAt: String?; public let lastOutcome: String? }
struct BackupFolder: Encodable { let destination: String }
/// The disk Atlas keeps its data on and what Atlas itself holds there (UC-L24). Sizes only: no name, path or content.
public struct StorageStatus: Decodable, Sendable {
    public struct Held: Decodable, Sendable { public let category: String; public let bytes: Int64 }
    public let pressure: String; public let freeBytes: Int64; public let totalBytes: Int64; public let categories: [Held]
    public var usedShare: Double { totalBytes > 0 ? min(1, max(0, Double(totalBytes - freeBytes) / Double(totalBytes))) : 0 }
    public var atlasBytes: Int64 { categories.reduce(0) { $0 + $1.bytes } }
}
/// The owner's "Internet for answers" switch, read from the Core's public-research settings (its chat_internet field).
public struct PublicResearchState: Decodable, Sendable { public let chatInternet: Bool }
public struct ChatInternetRequest: Encodable, Sendable { public let chatInternet: Bool }

public struct AnswerEnvelope: Decodable, Sendable {
    public struct Verification: Decodable, Sendable { public let status: String; public let citationFailures: [Int] }
    public struct Coverage: Decodable, Sendable {
        public let state: String; public let searched: Int; public let total: Int?; public let asOf: String
    }
    public struct Citation: Decodable, Sendable {
        public struct Evidence: Decodable, Sendable {
            public let sourceType: String; public let sourceId: String; public let versionSha256: String
        }
        public let evidence: Evidence
        public let quote: String?
    }
    public struct SourceReason: Decodable, Sendable { public let sourceType: String; public let reasonCode: String }
    public struct Activity: Decodable, Sendable {
        public let modelCalls: Int; public let modelSearches: Int; public let modelSelection: String?
        public let inputTokens: Int?; public let outputTokens: Int?; public let generationMs: Int?
        public let tokensPerSecond: Double?
    }
    public let taskId: String; public let answer: String; public let verification: Verification
    public let citations: [Citation]; public let coverage: Coverage; public let limitations: [String]
    public let notSearched: [SourceReason]; public let withheldSources: [SourceReason]?
    public let searchAttemptedSources: [SourceReason]?; public let model: ModelDescriptor?; public let activity: Activity?
}
public struct SourcePassage: Decodable, Sendable { public let text: String }

/// A `partial_answer` stream event: one piece of the answer as the Core writes it. `delta` is the new text to add
/// after the text already shown. An `error` event means a source was withdrawn during the answer.
public struct PartialAnswerEvent: Decodable, Equatable, Sendable {
    public let seq: Int
    public let taskId: String
    public let type: String
    public let delta: String?
}

/// The answer as the Core streams it, folded from `partial_answer` events in sequence order. Shown in the answer
/// position with a "Writing" caption until the final answer replaces it. An `error` event blocks the streamed text
/// for the task, so nothing is shown until the final answer.
public struct StreamedAnswer: Equatable, Sendable {
    public private(set) var text = ""
    public private(set) var seq = 0
    public private(set) var blocked = false

    public init() {}

    public mutating func apply(_ events: [PartialAnswerEvent]) {
        for event in events.sorted(by: { $0.seq < $1.seq }) where event.seq > seq {
            seq = event.seq
            if event.type == "error" {
                blocked = true
                text = ""
            } else if event.type == "partial_answer", !blocked, let delta = event.delta {
                text += delta
            }
        }
    }

    /// The text to show now, or nil when there is none or it is blocked.
    public var shown: String? { blocked || text.isEmpty ? nil : text }
}

/// Reads the `partial_answer` and `error` events of one task from a Server-Sent Events body (`data: <StreamEvent JSON>` lines).
/// Other event types are skipped, and a frame that does not decode is skipped, so one bad line hides nothing after it.
public func parsePartialAnswerEvents(_ body: Data, taskID: String) -> [PartialAnswerEvent] {
    guard let text = String(data: body, encoding: .utf8) else { return [] }
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    var events: [PartialAnswerEvent] = []
    for line in text.split(whereSeparator: { $0.isNewline }) {
        guard line.hasPrefix("data:") else { continue }
        let json = line.dropFirst(5).trimmingCharacters(in: .whitespaces)
        guard let data = json.data(using: .utf8),
              let event = try? decoder.decode(PartialAnswerEvent.self, from: data),
              event.type == "partial_answer" || event.type == "error", event.taskId == taskID else { continue }
        events.append(event)
    }
    return events
}

public enum HistoryView: String, CaseIterable, Identifiable, Hashable, Sendable {
    case active, archived, all, pending
    public var id: String { rawValue }
}
public struct ConversationList: Decodable, Sendable {
    public struct Entry: Decodable, Identifiable, Sendable {
        public let taskId: String; public let question: String; public let state: TaskPhase; public let createdAt: String
        public let pinned: Bool; public let archived: Bool; public let answer: String
        public var id: String { taskId }
    }
    public let items: [Entry]; public let more: Bool; public let omitted: Int?; public let retention: String
}
public struct Briefing: Decodable, Sendable {
    public struct Snapshot: Decodable, Sendable { public let generatedAt: String; public let sections: [Section] }
    public struct Section: Decodable, Identifiable, Sendable {
        public let area: String; public let state: String; public let reason: String?
        public let items: [Item]; public let notChecked: [String]; public let omitted: Int?
        public var id: String { area }
    }
    public struct Item: Decodable, Identifiable, Sendable {
        public let id: String; public let title: String; public let priority: String; public let at: String?
        public let amount: String?; public let typical: String?; public let currency: String?; public let new: Bool
    }
    public let latest: Snapshot?; public let nextAt: String?; public let timezone: String
}

public struct PendingApprovalList: Decodable, Sendable {
    public struct Entry: Decodable, Identifiable, Sendable {
        public let approvalId: String; public let action: String; public let expiresAt: String
        public var id: String { approvalId }
    }
    public let items: [Entry]; public let truncated: Bool
}
public struct ApprovalReview: Sendable, Identifiable {
    public let approvalId: String; public let action: String; public let expiresAt: String
    /// Exact response text shown only in the explicit review sheet, never logged or executed.
    public let responseText: String
    internal let raw: Data
    public var id: String { approvalId }
}
public struct ApprovalResult: Decodable, Sendable { public let granted: Bool; public let declined: Bool? }


public struct HandoffList: Decodable, Sendable {
    public struct Entry: Decodable, Identifiable, Sendable {
        public let control: Bool?
        public let taskId: String
        public let expiresAt: String
        public let question: String
        public let state: TaskPhase
        public var id: String { taskId }
    }
    public let handoffs: [Entry]
    public let more: Bool
}

public struct HandoffRead: Decodable, Sendable {
    public let taskId: String
    public let state: TaskPhase
    public let answer: AnswerEnvelope?
}
public struct HandoffShared: Decodable, Sendable {
    public let taskId: String
    public let expiresAt: String
}
public struct HandoffRevoked: Decodable, Sendable { public let revoked: Bool }
/// SCR-07: the Core's signed update, as it reports it. `refused` is the Core's code when nothing was switched.
public struct UpdateStatus: Decodable, Sendable {
    public let installed: String?
    public let canRollBack: Bool
}
public struct UpdateResult: Decodable, Sendable {
    public let installed: String?
    public let restartNeeded: Bool
    public let refused: String?
}
public struct DeviceList: Decodable, Sendable {
    public struct Device: Decodable, Identifiable, Sendable {
        public let deviceId: String
        public let label: String
        public let pairedAt: String
        public let revoked: Bool?
        public let revokedAt: String?
        public let lastOkAt: String?
        /// UC-033: not_seen, online, offline or revoked as the Core reports it; absent from an older Core.
        public let state: String?
        public var connection: String {
            switch state {
            case "online": return "Online"
            case "offline": return "Offline"
            case "not_seen": return "Not seen yet"
            case "revoked": return "Revoked"
            default: return "Connection not reported"
            }
        }
        public var id: String { deviceId }
        public var isRevoked: Bool { revoked == true || revokedAt != nil }
    }
    public let devices: [Device]
}

/// UC-L16: the Core's ruling on a paired device's local cache (contract DeviceCacheDirective), carried by the sync and revoke replies.
/// The device keeps only the own-record domains named in `keep`, and only until `expiresAt`; `wipe` means purge now.
public struct DeviceCacheRuling: Decodable, Equatable, Sendable {
    public let keep: [String]
    public let wipe: Bool
    public let reason: String
    public let expiresAt: String?

    /// The one decision a device takes from a ruling at `now`. Fails closed: anything that is not a clearly kept, unexpired ruling purges.
    public func outcome(now: Date = Date()) -> DeviceCacheOutcome {
        if wipe { return .purge(reason: reason.isEmpty ? "wipe" : reason) }
        guard let text = expiresAt, let expiry = timestamp(text) else { return .purge(reason: "unreadable") }
        guard expiry > now else { return .purge(reason: "expired") }
        let kept = Set(keep).intersection(DeviceCacheRuling.ownRecordDomains)
        return kept.isEmpty ? .purge(reason: "nothing_kept") : .keep(kept)
    }

    /// The only domains a device may cache (Finance and Health are never cached on a device).
    public static let ownRecordDomains: Set<String> = ["calendar", "contacts", "inventory", "notes", "travel"]
}

public enum DeviceCacheOutcome: Equatable, Sendable {
    case keep(Set<String>)
    case purge(reason: String)
}

/// Sync reply. `cache` is optional so that a reply without a ruling (an older Core) is read as no ruling, which purges.
public struct DeviceSyncReply: Decodable, Sendable {
    public let cache: DeviceCacheRuling?
}

/// Revoke reply: the ruling that now applies to the revoked device.
public struct DeviceRevokeReply: Decodable, Sendable {
    public let revoked: Bool
    public let cache: DeviceCacheRuling?
}

/// DSK-01 / DSK-02: the owner's desktop session as the Core reports it.
public struct DesktopWindowChoice: Codable, Hashable, Sendable {
    public let app: String
    public let window: String
    public init(app: String, window: String) { self.app = app; self.window = window }
}
public struct DesktopSessionStatus: Decodable, Sendable {
    public struct Step: Decodable, Sendable { public let action: String; public let app: String; public let window: String; public let outcome: String }
    public let state: String
    public let expiresIn: Int
    public let chosen: [DesktopWindowChoice]
    public let steps: [Step]
}
public struct DesktopWindowList: Decodable, Sendable {
    public struct Window: Decodable, Hashable, Sendable { public let app: String; public let title: String }
    public let windows: [Window]
    public let error: String?
}
public struct AgentRunState: Decodable, Sendable { public let taskId: String; public let state: TaskPhase; public let paused: Bool }
/// UC-033: a task shared with control: its state and steps, and for a review the exact reply to show the person.
public struct HandoffControlResult: Decodable, Sendable {
    public struct Step: Decodable, Sendable { public let tool: String; public let state: String; public let approvalId: String? }
    public let taskId: String
    public let state: TaskPhase
    public let paused: Bool
    public let steps: [Step]
    public let digest: String?
    public var reviewText: String?
}

// API 1.1 Finance, Health and Photo projections (core/contracts/atlas-contracts.1.1.schema.json).
// Only the fields the screens show are decoded; amounts and dates stay as the Core wrote them.
public struct FinanceSummary: Decodable, Sendable {
    public struct CashFlow: Decodable, Sendable { public let month: String; public let currency: String; public let income: String?; public let expense: String?; public let net: String? }
    public struct Unusual: Decodable, Sendable { public let day: String; public let category: String; public let currency: String; public let amount: String; public let typical: String? }
    public struct PlannedBill: Decodable, Sendable { public let description: String; public let dueDate: String; public let amount: String; public let currency: String; public let paymentState: String? }
    public let state: String
    public let currency: String?
    public let transactionCount: Int?
    public let cashFlow: [CashFlow]?
    public let unusual: [Unusual]?
    public let plannedBills: [PlannedBill]?
}

public struct HealthSummary: Decodable, Sendable {
    public struct Latest: Decodable, Sendable { public let date: String; public let value: String; public let basis: String? }
    public struct Measure: Decodable, Sendable {
        public let measure: String; public let unit: String; public let count: Int
        public let latest: Latest?; public let minimum: String?; public let maximum: String?; public let average: String?
    }
    public let state: String
    public let readingCount: Int?
    public let measures: [Measure]?
}

public struct PhotoTimeline: Decodable, Sendable {
    public struct Item: Decodable, Sendable { public let id: String; public let takenAt: String; public let kind: String; public let favourite: Bool? }
    public struct Month: Decodable, Sendable { public let month: String; public let photos: Int; public let videos: Int }
    /// `unavailable` has no other fields; `metadata_snapshot` carries the timeline.
    public let state: String
    public let totalInSnapshot: Int?
    public let latest: [Item]?
    public let months: [Month]?
}

// API 1.1 Library search, Home energy and connected portfolio (core/contracts/atlas-contracts.1.1.schema.json).
// Only the fields the screens show are decoded.
public struct LibraryResult: Decodable, Sendable {
    public struct Item: Decodable, Sendable {
        public let sourceId: String; public let sourceType: String; public let title: String
        public let excerpt: String; public let fileName: String?
    }
    /// `state` is one of results, no_results, denied, partial, partial_no_results.
    public let state: String
    public let results: [Item]
}

/// NA-93: the owner's indexed document names, newest first (GET /v1/library/documents). Names and dates only; no text.
public struct DocumentList: Decodable, Sendable {
    public struct Item: Decodable, Sendable {
        public let sourceId: String; public let title: String; public let modified: String?
    }
    public let documents: [Item]
}

/// Weather for the Home quiet line (GET /v1/weather). Closed contract: only `configured` (with values) and `not_configured` decode.
/// Any other status, or a reply that does not match this shape, makes the client throw and the line stays hidden.
public struct WeatherReport: Decodable, Sendable {
    public enum Status: String, Decodable, Sendable { case configured, notConfigured = "not_configured" }
    public let status: Status
    public let area: String?
    /// Temperature in tenths of a degree Celsius, as the Core stores it.
    public let temperatureTenthsC: Int?
    public let condition: String?
    public let observedAt: String?

    /// The one quiet line, or nil when the Core is not configured or any value is missing. Never a placeholder.
    public var line: String? {
        guard status == .configured, let area, !area.isEmpty, let tenths = temperatureTenthsC else { return nil }
        let magnitude = abs(tenths)
        let sign = tenths < 0 ? "-" : ""
        let temperature = "\(sign)\(magnitude / 10).\(magnitude % 10) °C"
        let parts: [String] = [area, temperature, condition.flatMap { $0.isEmpty ? nil : $0.capitalized }].compactMap { $0 }
        return parts.joined(separator: " · ")
    }
}

/// Mail items to act on (GET /v1/mail/useful). Kind, sender, date and, for a bill, an amount and due day. No subject or body.
public struct MailUseful: Decodable, Sendable {
    public struct Item: Decodable, Sendable, Identifiable {
        public let sourceId: String; public let kind: String; public let sender: String
        public let date: String?; public let amount: String?; public let due: String?
        public var id: String { sourceId }
    }
    public let state: String
    public let items: [Item]
}

public struct HomeEnergy: Decodable, Sendable {
    public struct Summary: Decodable, Sendable { public let measuredWh: Int; public let estimatedWh: Int; public let missingSeconds: Int }
    /// `available` carries `summary`; any other status is shown as one plain line.
    public let status: String
    public let summary: Summary?
}

public struct ConnectedPortfolio: Decodable, Sendable {
    public struct Instrument: Decodable, Sendable { public let instrument: String; public let currency: String; public let valueMinor: Int; public let lots: Int }
    /// `reported` carries the instruments and totals; `not_permitted`, `not_connected` and `unavailable` do not.
    public let status: String
    public let coverage: String?
    public let stale: Bool?
    public let instruments: [Instrument]?
    public let totalsByCurrency: [String: Int]?
}
/// Connector listing (GET /v1/connectors, owner only). `state` is connected, not_connected or needs_attention;
/// `problem` says why a link needs attention (for example unauthorised or identity_changed).
public struct ConnectorList: Decodable, Sendable {
    public struct Connector: Decodable, Identifiable, Sendable {
        public let id: String
        public let title: String
        public let summary: String?
        public let state: String
        public let problem: String?
    }
    public let connectors: [Connector]
}

/// Every source, one row each (GET /v1/sources). `status` is connected, not_connected, needs_setup or blocked; `action` is
/// allow (consent route), connect (Gmail sign-in for mail), setup (show `explainNext`) or nil (no button).
public struct SourceList: Decodable, Sendable {
    public struct Source: Decodable, Identifiable, Sendable {
        public let id: String
        public let title: String
        public let status: String
        public let detail: String?
        public let action: String?
        public let explainNext: String?
        public init(id: String, title: String, status: String, detail: String?, action: String?, explainNext: String?) {
            self.id = id; self.title = title; self.status = status; self.detail = detail; self.action = action; self.explainNext = explainNext
        }
    }
    public let sources: [Source]
    public init(sources: [Source]) { self.sources = sources }

    /// Shown when the Core does not answer: every known source reads as not connected, with the button it would use.
    public static let notConnected = SourceList(sources: [
        ("finance", "Money"), ("health", "Health"), ("mail", "Mail"), ("attachments", "Attachments"), ("documents", "Documents"),
        ("travel", "Travel"), ("photos", "Photos"), ("calendar", "Calendar"), ("notes", "Notes"),
    ].map { id, title in
        Source(id: id, title: title, status: "not_connected", detail: nil, action: id == "mail" ? "connect" : "allow", explainNext: nil)
    })
}

extension SourceList.Source {
    /// The one plain sentence a Setup button shows. Weather: the Core has no chat parser for a city, so the step is the
    /// owner's weather.json file. Any other source shows the Core's explain_next text, or says there is no step yet.
    public var setupSentence: String {
        if id == "weather" { return "Save your city as the location in weather.json in your Atlas data folder." }
        return explainNext ?? "Atlas has no setup step for this source yet."
    }

    /// Plain words for the status. A blocked source shows the Core's own detail.
    public var plainStatus: String {
        switch status {
        case "connected": return "Connected"
        case "needs_setup": return "Needs setup"
        case "blocked": return detail ?? "Blocked"
        default: return "Not connected"
        }
    }
    /// The one button's words, or nil when the Core gives no action.
    public var buttonLabel: String? {
        switch action {
        case "allow": return "Allow"
        case "connect": return "Connect"
        case "setup": return "Setup"
        default: return nil
        }
    }
}

// GET /v1/pages/{page} (API 1.1). The Core gathers, combines and processes each page; the apps only lay out the reply.
/// The pages the apps show. The name is the only thing an app sends; any other page is never requested.
public enum CorePage: String, CaseIterable, Sendable {
    case today, money, health, photos, energy, travel, documents
}

/// One page as the Core returns it. `status` is `ok` or `no_source`; a `no_source` page carries no visuals.
public struct PageSurface: Decodable, Sendable {
    public let status: String
    public let page: String
    public let summary: [String: PageValue]
    public let visuals: [PageVisual]
    public let insights: [PageInsight]
    public let modelUnavailable: Bool

    private enum CodingKeys: String, CodingKey { case status, page, summary, visuals, insights, modelUnavailable }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try c.decode(String.self, forKey: .status)
        page = try c.decode(String.self, forKey: .page)
        summary = try c.decodeIfPresent([String: PageValue].self, forKey: .summary) ?? [:]
        visuals = try c.decodeIfPresent([PageVisual].self, forKey: .visuals) ?? []
        insights = try c.decodeIfPresent([PageInsight].self, forKey: .insights) ?? []
        modelUnavailable = try c.decodeIfPresent(Bool.self, forKey: .modelUnavailable) ?? false
    }
}

/// One visual of a page. `kind` is ring, split, timeline, track, grid, list or carousel; an unknown kind is drawn as nothing.
public struct PageVisual: Decodable, Sendable {
    public let kind: String
    public let title: String?
    public let value: String?
    public let items: [PageValue]

    private enum CodingKeys: String, CodingKey { case kind, title, value, items }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = try c.decode(String.self, forKey: .kind)
        title = try c.decodeIfPresent(String.self, forKey: .title)
        value = try c.decodeIfPresent(String.self, forKey: .value)
        items = try c.decodeIfPresent([PageValue].self, forKey: .items) ?? []
    }

    /// The items that are objects, each as one row. Other items are skipped.
    public var rows: [PageRow] {
        items.enumerated().compactMap { index, item in
            guard case .object(let fields) = item else { return nil }
            return PageRow(id: index, fields: fields)
        }
    }

    /// The pins of a `map` visual: each item with a latitude and longitude the Core wrote. Items without coordinates are skipped.
    public var mapPins: [MapPin] {
        guard kind == "map" else { return [] }
        return items.enumerated().compactMap { index, item in
            guard case .object(let fields) = item,
                  let latitude = fields["latitude"]?.number, let longitude = fields["longitude"]?.number,
                  (-90...90).contains(latitude), (-180...180).contains(longitude) else { return nil }
            let row = PageRow(id: index, fields: fields)
            return MapPin(id: "\(index)-\(fields["id"]?.text ?? "")", title: row.text("title") ?? row.label,
                          detail: row.text("detail") ?? "", latitude: latitude, longitude: longitude)
        }
    }
}

/// One pin of a map visual: the Core's title and detail for a place, at its latitude and longitude.
public struct MapPin: Identifiable, Sendable, Equatable {
    public let id: String
    public let title: String
    public let detail: String
    public let latitude: Double
    public let longitude: Double
}

/// One item of a visual. Its text and numbers are the Core's; nothing here computes a figure.
public struct PageRow: Identifiable, Sendable {
    public let id: Int
    public let fields: [String: PageValue]

    public var label: String { text("label") ?? text("title") ?? text("name") ?? "" }
    public var value: String { text("value") ?? text("text") ?? "" }
    public var due: Bool { if case .bool(true)? = fields["due"] { return true }; return false }

    public func text(_ key: String) -> String? { fields[key]?.text }
    public func number(_ key: String) -> Double? { fields[key]?.number }

    /// The item's other fields that carry text, in key order, for a drill-in.
    public var details: [PageField] {
        let shown: Set<String> = ["label", "title", "name", "value", "text", "due"]
        return fields.keys.sorted().compactMap { key in
            guard !shown.contains(key), let text = fields[key]?.text else { return nil }
            return PageField(name: key, text: text)
        }
    }
}

public struct PageField: Identifiable, Sendable {
    public let name: String
    public let text: String
    public var id: String { name }
}

/// One insight card the Core wrote: a title, a value and where it came from, or what to do next.
public struct PageInsight: Decodable, Sendable {
    public let kind: String?
    public let title: String?
    public let value: String?
    public let detail: String?
    public let source: String?
    public let action: String?
}

/// A JSON value as the Core sent it. Used only to read text and numbers the Core put in a page.
public enum PageValue: Decodable, Sendable, Equatable {
    case string(String), number(Double), bool(Bool), null, array([PageValue]), object([String: PageValue])

    public init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let n = try? c.decode(Double.self) { self = .number(n) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([PageValue].self) { self = .array(a) }
        else { self = .object(try c.decode([String: PageValue].self)) }
    }

    /// The text the Core wrote: a string as it is, a whole number without a decimal point. Nil for other kinds.
    public var text: String? {
        switch self {
        case .string(let s): return s
        case .number(let n): return n.rounded() == n ? String(Int(n)) : String(n)
        default: return nil
        }
    }

    /// A number, or a string the Core wrote as a plain number. Nil otherwise.
    public var number: Double? {
        switch self {
        case .number(let n): return n
        case .string(let s): return Double(s.trimmingCharacters(in: .whitespaces))
        default: return nil
        }
    }
}

// Governed memory workflows (API 1.1). These contracts expose the Core's existing
// owner-only operations; native clients do not keep a second memory store.
public struct MemoryProvenance: Decodable, Sendable {
    public let kind: String
    public let sourceId: String?
    public let location: String?
    public let reason: String?
    public let fromFeedback: Bool?
    public let fromAnswer: String?
}

public struct MemoryHistoryEntry: Decodable, Sendable {
    public let version: Int
    public let text: String
    public let provenance: MemoryProvenance
    public let confidence: String
    public let replacedAt: String
}

public struct MemoryRecord: Decodable, Sendable, Identifiable {
    public let memoryId: String
    public let text: String
    public let topic: String?
    public let category: String?
    public let provenance: MemoryProvenance
    public let confidence: String
    public let version: Int
    public let createdAt: String
    public let updatedAt: String
    public let expiresAt: String?
    public let history: [MemoryHistoryEntry]
    public var id: String { memoryId }
}

public struct MemoryList: Decodable, Sendable {
    public let items: [MemoryRecord]
    public let truncated: Bool
    public let nextCursor: String?
}

public struct MemoryDeletionList: Decodable, Sendable {
    public struct Item: Decodable, Sendable, Identifiable {
        public let memoryId: String
        public let deletedAt: String
        public let versionsRemoved: Int
        public let reason: String
        public var id: String { memoryId }
    }
    public let items: [Item]
    public let truncated: Bool
    public let nextCursor: String?
}

public struct MemorySourcePreview: Decodable, Sendable {
    public let text: String
    public let truncated: Bool
}

public struct MemoryDeleteOutcome: Decodable, Sendable {
    public let status: String
    public let code: String
    public let approvalId: String?
    public let category: Int?
}

public struct MemoryDeletionResult: Decodable, Sendable {
    public let deleted: [String]
    public let notFound: [String]
}

public struct MemorySearchRequest: Encodable, Sendable {
    public let query: String
    public let settingsPage: Bool
    public let category: String?
    public let cursor: String?
}

public struct MemoryRememberRequest: Encodable, Sendable {
    public let text: String
    public let topic: String?
    public let category: String?
    public let confidence: String?
    public let expiresAt: String?
}

public struct MemoryCorrectRequest: Encodable, Sendable {
    public let memoryId: String
    public let expectedVersion: Int
    public let text: String
}

public struct MemoryExpiryRequest: Encodable, Sendable {
    public let memoryId: String
    public let expectedVersion: Int
    public let expiresAt: String?

    private enum CodingKeys: String, CodingKey { case memoryId, expectedVersion, expiresAt }
    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(memoryId, forKey: .memoryId)
        try c.encode(expectedVersion, forKey: .expectedVersion)
        // nil is an explicit JSON null: it clears an expiry rather than leaving it unchanged.
        try c.encode(expiresAt, forKey: .expiresAt)
    }
}

public struct MemorySourceRequest: Encodable, Sendable {
    public let memoryId: String
    public let version: Int
}

public struct MemoryDeletionReview: Encodable, Sendable {
    public let sourceId: String
    public let snapshot: String
}

public struct MemoryDeleteRequest: Encodable, Sendable {
    public let memoryIds: [String]
    public let review: MemoryDeletionReview?
    public let approvalId: String?
}

