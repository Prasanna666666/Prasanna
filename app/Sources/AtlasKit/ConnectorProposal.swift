import Foundation

/// UC-L12 Approval changed after preview, from the Connections screen: the owner proposes one connector action that asks first (send, spend, unlock),
/// sees the exact payload the Core will run in the approval sheet, and approves or declines. The Core binds the approval to that exact payload; the app
/// sends only the payload the Core returned, and if the owner edits the details after the preview the approval is invalidated and nothing is sent.
public protocol ActionClient: AnyObject {
    func act(_ action: String, payload: [String: Any], approvalID: String?) throws -> [String: Any]
    func approve(approvalID: String) throws -> Bool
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
        connector.isConnected ? connector.changes.filter { $0.asksFirst && !$0.name.isEmpty } : []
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
    public static let notDoneMessage = "That could not be done. Nothing was changed."

    /// Propose the draft's action to the Core as the owner. Nothing runs until the owner approves.
    public static func propose(client: any ActionClient, draft: ConnectorActionDraft, now: Date = Date()) async throws -> ProposalStep {
        if let problem = draft.problem() { return .refused(problem) }
        let action = draft.action, payload = draft.payload
        let outcome = try await Task.detached { try client.act(action, payload: payload, approvalID: nil) }.value
        return step(outcome, action: action, title: draft.change.title, now: now)
    }

    static func step(_ outcome: [String: Any], action: String, title: String?, now: Date) -> ProposalStep {
        switch outcome["status"] as? String {
        case "done": return .done
        case "needs_approval":
            guard let approvalID = outcome["approval_id"] as? String, let category = outcome["category"] as? Int, let exact = outcome["exact_payload"] as? [String: Any],
                  let summary = ApprovalDescriber.describe(approvalID: approvalID, action: action, payload: exact, category: category, title: title) else {
                return .refused(notDoneMessage)  // an action Atlas cannot describe is never presented for approval
            }
            return .needsApproval(ApprovalFlow(summary: summary, expiresAt: now.addingTimeInterval(540)), exactPayload: exact)
        default: return .refused(notDoneMessage)
        }
    }

    /// The owner edited the details after the preview: the approval no longer applies (it must be asked for again).
    public static func detailsChanged(_ flow: inout ApprovalFlow, to draft: ConnectorActionDraft) { flow.payloadChanged(to: draft.payload) }

    /// The owner approved: record the approval, then run exactly the payload that was previewed. An invalidated, declined or expired approval sends
    /// nothing. If the Core asks again (the payload it was given is not the one approved), it is reported as changed and nothing ran.
    public static func approve(
        client: any ActionClient, flow: inout ApprovalFlow, exactPayload: [String: Any],
        now: Date = Date(), isCurrent: () -> Bool = { true }
    ) async {
        guard flow.approved(now: now) else { return }
        let approvalID = flow.summary.approvalID, action = flow.summary.action
        do {
            let granted = try await Task.detached { try client.approve(approvalID: approvalID) }.value
            guard granted else { flow.finished(success: false, message: "The approval could not be recorded."); return }
            guard isCurrent() else { flow.finished(success: false, message: changedMessage); return }
            let outcome = try await Task.detached { try client.act(action, payload: exactPayload, approvalID: approvalID) }.value
            switch outcome["status"] as? String {
            case "done": flow.finished(success: true, message: "")
            case "needs_approval": flow.finished(success: false, message: changedMessage)
            default: flow.finished(success: false, message: notDoneMessage)
            }
        } catch {
            flow.finished(success: false, message: (error as? AtlasError)?.message ?? notDoneMessage)
        }
    }
}
