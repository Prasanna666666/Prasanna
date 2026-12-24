import CryptoKit
import Foundation

/// The signed API 1.1 calls this client makes. Mirrors core/client/atlas_client.py. Every route here is one the Core already serves; the Core alone decides who may use it.
public final class CoreClient: @unchecked Sendable {
    public typealias Object = [String: Any]
    private let transport: any HTTPTransport
    private let signer: Curve25519.Signing.PrivateKey
    private let clientID: String
    private let version = "1.1"

    public init(transport: any HTTPTransport, signer: Curve25519.Signing.PrivateKey, clientID: String) {
        self.transport = transport; self.signer = signer; self.clientID = clientID
    }

    private func callBytes(_ method: String, _ target: String, _ data: Data, signed: Bool = true) throws -> Object {
        var headers = signed
            ? try Signing.headers(signer: signer, clientID: clientID, version: version, method: method, target: target, body: data)
            : ["x-atlas-api-version": version]
        headers["content-type"] = "application/json"
        let response = try transport.send(method: method, target: target, headers: headers, body: data)
        guard response.headers["x-atlas-api-version"] == version else { throw AtlasError.local("reply_unverified") }
        let value = (try? JSONSerialization.jsonObject(with: response.body)) as? Object
        if response.status >= 400 { throw AtlasError.core(code: value?["code"] as? String ?? "internal_error") }
        guard let value else { throw AtlasError.local("reply_unverified") }
        return value
    }

    private func get(_ target: String) throws -> Object { try callBytes("GET", target, Data()) }
    private func post(_ target: String, _ body: Object = [:]) throws -> Object {
        try callBytes("POST", target, body.isEmpty ? Data() : try JSONSerialization.data(withJSONObject: body))
    }
    private func rows(_ value: Object, _ key: String) -> [Object] { value[key] as? [Object] ?? [] }

    public func pairDevice(_ body: Object) throws -> Object {
        try callBytes("POST", "/v1/devices/pair", try JSONSerialization.data(withJSONObject: body), signed: false)
    }

    /// Any enrolled client may call this; `forbidden` here (and only here) means this device was revoked.
    public func probe() throws { _ = try get("/v1/index/status") }

    // Chat and tasks. The body is built once and re-sent unchanged, so a lost reply cannot create a second task.
    public static func questionBody(_ question: String, scope: [String]) throws -> Data {
        try JSONSerialization.data(withJSONObject: [
            "objective": question, "source_scope": scope, "budget": ["max_seconds": 120, "max_retries": 1],
            "idempotency_key": UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased(),
        ])
    }
    public func submit(_ body: Data) throws -> String {
        guard let id = try callBytes("POST", "/v1/tasks", body)["task_id"] as? String else { throw AtlasError.local("reply_unverified") }
        return id
    }
    public func task(_ id: String) throws -> Object { try get("/v1/tasks/\(id)") }
    public func answer(_ id: String) throws -> Object { try get("/v1/tasks/\(id)/answer") }
    public func cancel(_ id: String) throws { _ = try post("/v1/tasks/\(id)/cancel") }

    // Tasks the owner shared with this device (read only).
    public func handoffs() throws -> [Object] { rows(try get("/v1/handoffs"), "handoffs") }
    public func handoff(_ taskID: String) throws -> Object { try post("/v1/handoffs/read", ["task_id": taskID]) }

    // Owner client only.
    public func checkOwner() throws { _ = try get("/v1/consent") }
    public func share(_ taskID: String, with deviceID: String) throws { _ = try post("/v1/handoffs/share", ["task_id": taskID, "device_id": deviceID]) }
    public func conversations(_ query: String) throws -> [Object] { rows(try post("/v1/conversations/search", ["query": query, "view": "all"]), "items") }
    public func attention() throws -> [Object] { rows(try get("/v1/attention"), "items") }
    public func pendingApprovals() throws -> [Object] { rows(try get("/v1/actions/pending"), "items") }
    public func reviewApproval(_ id: String) throws -> Object { try post("/v1/actions/pending/review", ["approval_id": id]) }
    public func approvalHistory() throws -> [Object] { rows(try post("/v1/actions/decisions", ["query": ""]), "items") }
    public func approve(_ id: String) throws -> Bool { try post("/v1/actions/approve", ["approval_id": id])["granted"] as? Bool ?? false }
    public func decline(_ id: String) throws { _ = try post("/v1/actions/approve", ["approval_id": id, "decision": "decline"]) }
    public func devices() throws -> [Object] { rows(try get("/v1/devices"), "devices") }
    public func deviceOffer() throws -> Object { try post("/v1/devices/offer") }
    public func revoke(_ deviceID: String) throws { _ = try post("/v1/devices/revoke", ["device_id": deviceID]) }

    /// Carry out an action the owner has approved. The key is derived from the approval, so sending it again after a lost reply is the same action.
    public func execute(_ approved: ApprovedAction) throws -> Object {
        guard let payload = try JSONSerialization.jsonObject(with: approved.payload) as? Object else { throw AtlasError.local("payload") }
        if approved.action == "conversation.erase", let taskID = payload["task_id"] as? String {
            return try post("/v1/conversations/change", ["change": "delete", "task_id": taskID, "approval_id": approved.approvalID])
        }
        return try post("/v1/actions", ["action": approved.action, "payload": payload,
                                        "approval_id": approved.approvalID, "idempotency_key": approved.idempotencyKey])
    }
}
