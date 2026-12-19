import Foundation

/// UC-L12 Approval changed after preview, from the Connections screen: the owner proposes one connector action that asks first (send, spend, unlock),
/// sees the exact payload the Core will run in the approval sheet, and approves or declines. The Core binds the approval to that exact payload; the app
/// sends only the payload the Core returned, and if the owner edits the details after the preview the approval is invalidated and nothing is sent.
public protocol ActionClient: AnyObject {
    func act(_ action: String, payload: [String: Any], approvalID: String?) throws -> [String: Any]
    func approve(approvalID: String) throws -> Bool
    func declineApproval(_ approvalID: String) throws -> Bool
    func actionReceipts() throws -> [String: Any]
}

public extension ActionClient {
    func actionReceipts() throws -> [String: Any] { [:] }
}

extension CoreClient: ActionClient {}

/// The details the owner types for one connector action: named values, all plain text. The connector service defines what it needs.
public struct ConnectorActionDraft: Equatable {
    public struct Detail: Equatable { public var name: String; public var value: String; public init(name: String = "", value: String = "") { self.name = name; self.value = value } }

    public let connectorID: String
    public let change: ConnectorView.Change
    public var details: [Detail]

    public init(connectorID: String, change: ConnectorView.Change, details: [Detail] = [Detail()]) { self.connectorID = connectorID; self.change = change; self.details = details }

    /// Only a change that asks first is proposed from here (a reversible change runs without asking, and is not an approval flow).
    public static func offered(for connector: ConnectorView) -> [ConnectorView.Change] {
        connector.isConnected ? connector.changes.filter { $0.asksFirst && !$0.name.isEmpty && !(connector.id == "travel" && $0.name == "book") && !(connector.id == "shopping" && $0.name == "purchase") } : []
    }

    /// The action the Core runs: `<connector id>.<action name>`.
    public var action: String { "\(connectorID).\(change.name)" }

    public var payload: [String: Any] {
        var out: [String: Any] = [:]
        for d in details { out[Self.key(d.name)] = d.value.trimmingCharacters(in: .whitespacesAndNewlines) }
        return out
    }

    static func key(_ name: String) -> String { name.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().replacingOccurrences(of: " ", with: "_") }

    /// What is wrong, in plain words, or nil when it can be proposed.
    public func problem() -> String? {
        if details.isEmpty { return "Add at least one detail." }
        var seen = Set<String>()
        for d in details {
            let k = Self.key(d.name)
            guard !k.isEmpty, k.count <= 32, k.allSatisfy({ ($0 >= "a" && $0 <= "z") || $0 == "_" }) else { return "Name each detail with letters only, for example door or recipient." }
            guard seen.insert(k).inserted else { return "Each detail needs a different name." }
            if d.value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return "Fill in every detail." }
        }
        return nil
    }
}

/// What happened when the owner proposed or approved.
public enum ProposalStep {
    /// Shown in the approval sheet; `exactPayload` is what the Core will run, never a rebuilt copy.
    case needsApproval(ApprovalFlow, exactPayload: [String: Any])
    case done
    case refused(String)
}

@MainActor
public enum ProposalRunner {
    public static let changedMessage = "The details changed, so this approval no longer applies. Nothing was sent."
    public static let declineUnconfirmedMessage = "Nothing was submitted. Atlas couldn’t confirm that the old approval was withdrawn."
    public static let notDoneMessage = "That could not be done. Nothing was changed."
    public static let approvalStorageMessage = "Atlas couldn’t save the approval. Nothing was run. Restart Atlas before trying again."
    public static let unknownOutcomeMessage = "Atlas couldn’t confirm what happened. Check Action receipts and the original service before trying again."
    private static let bridgeSuccess: [String: (state: String, description: String)] = [
        "home.unlock_door": ("unlocked", "The bridge reported the unlock."),
        "work.post_message": ("sent", "The service reported the post was sent."),
        "messaging.send_message": ("sent", "The service reported the message was sent."),
        "cloud_storage.upload": ("uploaded", "The service reported the upload completed."),
    ]

    /// Propose the draft's action to the Core as the owner. Nothing runs until the owner approves.
    public static func propose(client: any ActionClient, draft: ConnectorActionDraft, now: Date = Date()) async throws -> ProposalStep {
        if let problem = draft.problem() { return .refused(problem) }
        let action = draft.action, payload = draft.payload
        do {
            let outcome = try await Task.detached { try client.act(action, payload: payload, approvalID: nil) }.value
            return step(outcome, action: action, title: draft.change.title, now: now)
        } catch AtlasError.core(let code) {
            if code == "outcome_unknown" { return .refused(unknownOutcomeMessage) }
            throw AtlasError.core(code: code)
        } catch {
            // A non-Core error is not proof the request never reached the action gateway.
            return .refused(unknownOutcomeMessage)
        }
    }

    public static func step(_ outcome: [String: Any], action: String, title: String?, now: Date) -> ProposalStep {
        switch outcome["status"] as? String {
        case "done": return .done
        case "needs_approval":
            guard let approvalID = outcome["approval_id"] as? String, let category = outcome["category"] as? Int, let exact = outcome["exact_payload"] as? [String: Any],
                  let summary = ApprovalDescriber.describe(approvalID: approvalID, action: action, payload: exact, category: category, title: title) else {
                return .refused(notDoneMessage)  // an action Atlas cannot describe is never presented for approval
            }
            guard var expires = approvalExpiry(outcome, requestedAt: now) else { return .refused(notDoneMessage) }
            if ["travel.book", "shopping.purchase"].contains(action) {
                guard let quoteExpiry = SourceAccessHistory.date(exact["expires_at"]) else { return .refused(notDoneMessage) }
                expires = min(expires, quoteExpiry)
                if action == "shopping.purchase", exact["cancellation"] as? String == "cancellable" {
                    guard let cancellationEnds = SourceAccessHistory.date(exact["cancel_before"]) else { return .refused(notDoneMessage) }
                    expires = min(expires, cancellationEnds)
                }
            }
            return .needsApproval(ApprovalFlow(summary: summary, expiresAt: expires), exactPayload: exact)
        default:
            switch outcome["code"] as? String {
            case "approval_state_unavailable": return .refused(approvalStorageMessage)
            case "outcome_unknown": return .refused(unknownOutcomeMessage)
            case "quote_already_attempted": return .refused(unknownOutcomeMessage)
            default: return .refused(notDoneMessage)
            }
        }
    }

    private static func approvalExpiry(_ outcome: [String: Any], requestedAt: Date) -> Date? {
        guard let raw = outcome["approval_expires_at"] else {
            return requestedAt.addingTimeInterval(540)  // legacy Core only; based on request start, not arrival time
        }
        guard let stamp = raw as? String else { return nil }
        let plain = ISO8601DateFormatter()
        if let date = plain.date(from: stamp) { return date }
        plain.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return plain.date(from: stamp)
    }

    /// The owner edited the details after the preview: the approval no longer applies (it must be asked for again).
    public static func detailsChanged(_ flow: inout ApprovalFlow, to draft: ConnectorActionDraft) { flow.payloadChanged(to: draft.payload) }

    /// The owner approved: record the approval, then run exactly the payload that was previewed. An invalidated, declined or expired approval sends
    /// nothing. If the Core asks again (the payload it was given is not the one approved), it is reported as changed and nothing ran.
    public static func approve(
        client: any ActionClient, flow: inout ApprovalFlow, exactPayload: [String: Any],
        now: Date = Date(), clock: () -> Date = { Date() }, isCurrent: () -> Bool = { true }
    ) async {
        guard flow.approved(now: now) else { return }
        guard isCurrent(), ApprovalDescriber.payloadFingerprint(exactPayload) == flow.summary.fingerprint else {
            flow.finished(success: false, message: changedMessage)
            return
        }
        let approvalID = flow.summary.approvalID, action = flow.summary.action
        var attempted = false
        do {
            let granted = try await Task.detached { try client.approve(approvalID: approvalID) }.value
            guard granted else { flow.finished(success: false, message: "The approval could not be recorded."); return }
            guard isCurrent(), !Task.isCancelled else {
                await abandon(client: client, flow: &flow, approvalID: approvalID, confirmedMessage: changedMessage)
                return
            }
            guard clock() < flow.expiresAt else {
                await abandon(client: client, flow: &flow, approvalID: approvalID,
                              confirmedMessage: "The approval expired before submission. No action was sent.")
                return
            }
            attempted = true
            flow.recordAttempt(reference: String(CoreClient.approvedActionKey(approvalID).prefix(12)))
            let outcome = try await Task.detached { try client.act(action, payload: exactPayload, approvalID: approvalID) }.value
            switch outcome["status"] as? String {
            case "done":
                if action == "travel.book" {
                    if let confirmation = bookingConfirmation(outcome, approved: exactPayload) {
                        flow.finished(success: true, message: confirmation)
                    } else {
                        flow.finished(success: false, message: unknownOutcomeMessage)
                    }
                } else if action == "shopping.purchase" {
                    if let confirmation = purchaseConfirmation(outcome, approved: exactPayload) {
                        flow.finished(success: true, message: confirmation)
                    } else {
                        flow.finished(success: false, message: unknownOutcomeMessage)
                    }
                } else if bridgeSuccess[action] != nil {
                    if let confirmation = bridgeConfirmation(outcome, action: action) {
                        flow.finished(success: true, message: confirmation)
                    } else {
                        flow.finished(success: false, message: unknownOutcomeMessage)
                    }
                } else {
                    flow.finished(success: true, message: "")
                }
            case "needs_approval": flow.finished(success: false, message: changedMessage)
            default:
                let code = outcome["code"] as? String
                let message: String
                switch code {
                case "outcome_unknown":
                    await resolveInterrupted(client: client, flow: &flow, isCurrent: isCurrent)
                    return
                case "quote_already_attempted": message = unknownOutcomeMessage
                case "approval_state_unavailable": message = approvalStorageMessage
                default: message = notDoneMessage
                }
                flow.finished(success: false, message: message)
            }
        } catch {
            if attempted {
                await resolveInterrupted(client: client, flow: &flow, isCurrent: isCurrent)
            } else {
                // The grant may have committed even if the reply was lost. Do not submit, and invalidate it if possible.
                await abandon(client: client, flow: &flow, approvalID: approvalID,
                              confirmedMessage: "The approval reply was lost, so Atlas withdrew it without submitting the action.")
            }
        }
    }

    private static func resolveInterrupted(client: any ActionClient, flow: inout ApprovalFlow, isCurrent: () -> Bool) async {
        let summary = flow.summary
        guard isCurrent(), !Task.isCancelled, summary.category == 1,
              bridgeSuccess[summary.action] == nil,
              !["travel.book", "shopping.purchase"].contains(summary.action) else {
            flow.finished(success: false, message: unknownOutcomeMessage)
            return
        }
        let receipts = try? await Task.detached { try client.actionReceipts() }.value
        if isCurrent(), !Task.isCancelled, let receipts, confirmsExactAttempt(receipts, summary: summary) {
            flow.finished(success: true, message: "Atlas found a matching completed action receipt. It did not resend the request.")
        } else {
            flow.finished(success: false, message: unknownOutcomeMessage)
        }
    }

    private static func confirmsExactAttempt(_ response: [String: Any], summary: ApprovalSummary) -> Bool {
        guard let rows = response["receipts"] as? [[String: Any]], rows.count <= 200 else { return false }
        let bound = rows.filter { row in
            row["action"] as? String == summary.action &&
            row["idempotency_key"] as? String == CoreClient.approvedActionKey(summary.approvalID)
        }
        guard bound.count == 1, let row = bound.first,
              row["status"] as? String == "done",
              let actionID = row["action_id"] as? String, !actionID.isEmpty,
              let approval = row["approval"] as? [String: Any] else { return false }
        return approval["reference"] as? String == summary.approvalID && approval["category"] as? Int == summary.category
    }

    private static func abandon(client: any ActionClient, flow: inout ApprovalFlow, approvalID: String, confirmedMessage: String) async {
        let cancelled = (try? await Task.detached { try client.declineApproval(approvalID) }.value) == true
        flow.finished(success: false, message: cancelled ? confirmedMessage : declineUnconfirmedMessage)
    }

    static func bridgeConfirmation(_ outcome: [String: Any], action: String) -> String? {
        guard let expected = bridgeSuccess[action], let result = outcome["result"] as? [String: Any],
              result["done"] as? Bool == true, result["effect_state"] as? String == expected.state,
              let reference = result["effect_reference"] as? String,
              reference.range(of: "^[A-Za-z0-9._-]{1,80}$", options: .regularExpression) != nil else { return nil }
        return "\(expected.description) Reference: \(reference)."
    }

    static func purchaseConfirmation(_ outcome: [String: Any], approved: [String: Any]) -> String? {
        guard let result = outcome["result"] as? [String: Any], let reference = result["order_reference"] as? String,
              reference.range(of: "^[A-Za-z0-9._-]{1,80}$", options: .regularExpression) != nil,
              let amount = result["paid_minor"] as? Int64, amount == approved["total_minor"] as? Int64,
              let currency = result["currency"] as? String, currency == approved["currency"] as? String else { return nil }
        return "Order confirmed. Reference: \(reference). Total: \(TravelBookingPreview.displayAmount(amount, currency: currency))."
    }

    static func bookingConfirmation(_ outcome: [String: Any], approved: [String: Any]) -> String? {
        guard let result = outcome["result"] as? [String: Any], let reference = result["booking_reference"] as? String,
              reference.range(of: "^[A-Za-z0-9._-]{1,80}$", options: .regularExpression) != nil,
              let amount = result["paid_minor"] as? Int64, amount == approved["total_minor"] as? Int64,
              let currency = result["currency"] as? String, currency == approved["currency"] as? String else { return nil }
        return "Booking confirmed. Reference: \(reference). Total: \(TravelBookingPreview.displayAmount(amount, currency: currency))."
    }

}
