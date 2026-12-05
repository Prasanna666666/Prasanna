import CryptoKit
import Foundation

/// The conversation path over the signed contract: ask, poll, cancel, answer, passage, consent. Mirrors core/client/atlas_client.py (the verified reference).
public final class CoreClient {
    public let transport: any HTTPTransport
    private let signer: Curve25519.Signing.PrivateKey
    private let clientID: String
    private let version = "1.1"

    public init(socketPath: String, signer: Curve25519.Signing.PrivateKey, clientID: String) {
        transport = UnixHTTP(path: socketPath); self.signer = signer; self.clientID = clientID
    }

    /// Any transport: the owner-only socket on the Mac, or a remote channel from a phone. The signing and the contract are the same.
    public init(transport: any HTTPTransport, signer: Curve25519.Signing.PrivateKey, clientID: String) {
        self.transport = transport; self.signer = signer; self.clientID = clientID
    }

    private func call(_ method: String, _ target: String, _ body: [String: Any]? = nil, signed: Bool = true) throws -> Any {
        let data = try body.map { try JSONSerialization.data(withJSONObject: $0) } ?? Data()
        let headers = signed ? try Signing.headers(signer: signer, clientID: clientID, version: version, method: method, target: target, body: data) : ["x-atlas-api-version": version]
        let response = try transport.send(method: method, target: target, headers: headers.merging(["content-type": "application/json"]) { $1 }, body: data)
        guard response.headers["x-atlas-api-version"] == version else { throw AtlasError.core(code: "unsupported_version") }  // a 1.1 client rejects a missing or different echo
        let value = (try? JSONSerialization.jsonObject(with: response.body)) ?? [:]
        if response.status >= 400 {
            let code = (value as? [String: Any])?["code"] as? String ?? "internal_error"
            throw AtlasError.core(code: Catalogue.shared.errors[code] != nil ? code : "internal_error")
        }
        return value
    }

    private func object(_ value: Any) throws -> [String: Any] {
        guard let dictionary = value as? [String: Any] else { throw AtlasError.core(code: "internal_error") }
        return dictionary
    }

    public func ask(question: String, scope: [String]) throws -> String {
        let record = try object(call("POST", "/v1/tasks", ["objective": question, "source_scope": scope, "budget": ["max_seconds": 120, "max_retries": 1], "idempotency_key": UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()]))
        return record["task_id"] as? String ?? ""
    }

    /// A signed request that asks for nothing: it fails with `forbidden` only when this client has been revoked. It must be a 1.1 route: the Core never negotiates `/v1/version` (it is handled and verified
    /// as 1.0), so a 1.1-signed request there is refused as `unauthenticated` before revocation is even looked at. The Core checks identity and revocation before routing, so any enrolled client may call this. Its answer is an IndexStatus (aggregate index counts and failure categories for permitted sources); the probe ignores the body. If this route ever gains a source or role check, confirmation of a
    /// revocation must move to a dedicated signed endpoint with a minimal answer first: a route-level refusal of a valid pairing must never erase the device.
    public func probe() throws { _ = try call("GET", "/v1/index/status") }
    public func state(_ taskID: String) throws -> String { try object(call("GET", "/v1/tasks/\(taskID)"))["state"] as? String ?? "failed" }
    public func cancel(_ taskID: String) throws { _ = try call("POST", "/v1/tasks/\(taskID)/cancel") }
    public func answer(_ taskID: String) throws -> [String: Any] { try object(call("GET", "/v1/tasks/\(taskID)/answer")) }
    /// UC-L08: why a finished task ended (its record's `terminal_reason`), and, when the model was not available, what Atlas found for it (no answer was written).
    public func failureReason(_ taskID: String) throws -> String? { try object(call("GET", "/v1/tasks/\(taskID)"))["terminal_reason"] as? String }
    public func searchOnly(_ taskID: String) throws -> [String: Any] { try object(call("GET", "/v1/tasks/\(taskID)/found")) }
    public func passage(_ taskID: String, index: Int) throws -> String { try object(call("GET", "/v1/tasks/\(taskID)/citations/\(index)"))["text"] as? String ?? "" }
    /// UC-007: one citation with where it is in its source, which version of the source it is and why the answer rests on it (a `PassageText`).
    public func citation(_ taskID: String, index: Int) throws -> [String: Any] { try object(call("GET", "/v1/tasks/\(taskID)/citations/\(index)")) }
    public func compute(kind: String, args: [String]) throws -> [String: Any] { try object(call("POST", "/v1/compute", ["kind": kind, "args": args])) }
    /// First run: enrol this client's public key as the OWNER client. Unsigned and accepted once, over the owner-only socket, while no owner client exists; afterwards the Core refuses it.
    /// `bootstrapCode` is the single-use first-run code the process that STARTED the Core handed to this app over a private channel; without it a Core started normally refuses.
    public func enrolSelf(bootstrapCode: String?) throws {
        var body: [String: Any] = ["client_id": clientID, "public_key": signer.publicKey.rawRepresentation.base64EncodedString(), "role": "owner"]
        if let bootstrapCode { body["bootstrap_code"] = bootstrapCode }
        _ = try call("POST", "/v1/enrol", body, signed: false)
    }

    /// A device's pairing request: unsigned (the device is not known yet) and guarded by the single-use code. The answer is the Core's proof of identity, which the caller must check before keeping anything.
    public func pairDevice(_ body: [String: Any]) throws -> [String: Any] { try object(call("POST", "/v1/devices/pair", body, signed: false)) }
    /// A device's queued offline operations, replayed in order. Each answer is applied, duplicate, conflict or rejected.
    public func sync(ops: [[String: Any]]) throws -> [String: Any] { try object(call("POST", "/v1/sync", ["ops": ops])) }

    public func mode() throws -> String { try object(call("GET", "/v1/mode"))["mode"] as? String ?? "default" }
    public func setMode(_ mode: String) throws -> String { try object(call("POST", "/v1/mode", ["mode": mode]))["mode"] as? String ?? "default" }
    public func consent() throws -> [String: Any] { try object(call("GET", "/v1/consent")) }
    public func enable(_ sources: [String]) throws -> [String: Any] { try object(call("POST", "/v1/consent", ["sources": sources])) }
    public func withdraw(grantID: String) throws -> [String: Any] { try object(call("DELETE", "/v1/consent/\(grantID)")) }
    public func indexStatus() throws -> [String: Any] { try object(call("GET", "/v1/index/status")) }

    public func unreadableFiles() throws -> UnreadableFileList {
        guard let result = UnreadableFileList(try object(call("GET", "/v1/index/unreadable"))) else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    public func identifyUnreadableFile(_ id: String) throws -> String {
        guard UnreadableFileList.validID(id) else { throw AtlasError.core(code: "invalid_request") }
        let response = try object(call("GET", "/v1/index/unreadable/\(id)"))
        guard response["file_id"] as? String == id, let path = response["relative_path"] as? String, !path.isEmpty,
              !path.hasPrefix("/"), !path.split(separator: "/").contains("..") else { throw AtlasError.core(code: "internal_error") }
        return path
    }

    /// Propose one typed action as the owner. The answer is done, needs_approval (with the exact payload and an approval id), refused or failed.
    public func act(_ action: String, payload: [String: Any], approvalID: String? = nil) throws -> [String: Any] {
        var body: [String: Any] = ["action": action, "payload": payload, "idempotency_key": UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()]
        if let approvalID { body["approval_id"] = approvalID }
        return try object(call("POST", "/v1/actions", body))
    }

    public func approve(approvalID: String) throws -> Bool { (try object(call("POST", "/v1/actions/approve", ["approval_id": approvalID])))["granted"] as? Bool ?? false }
    public func undo(actionID: String) throws -> [String: Any] { try object(call("POST", "/v1/actions/undo", ["action_id": actionID])) }

    /// UC-035: what one bulk change would do to each record, with the exact count. Nothing is written. `change` is find/replace for a rename or field/value for a field change.
    public func bulkPreview(domain: OwnDomain, kind: BulkKind, ids: [String], change: [String: String] = [:]) throws -> [String: Any] {
        var body: [String: Any] = ["domain": domain.rawValue, "kind": kind.rawValue, "ids": ids]
        for (key, value) in change { body[key] = value }
        return try object(call("POST", "/v1/actions/bulk/preview", body))
    }
    /// Run exactly the previewed set; the Core refuses, and writes nothing, if anything changed since the preview.
    public func bulkExecute(_ preview: BulkPreview) throws -> [String: Any] { try object(call("POST", "/v1/actions/bulk/execute", preview.executeBody)) }
    public func bulkUndo(bulkID: String) throws -> [String: Any] { try object(call("POST", "/v1/actions/bulk/undo", ["bulk_id": bulkID])) }

    /// Spending by month and category, computed by the Core from the owner's Finance records (only under a Finance grant).
    public func financeSummary() throws -> [String: Any] { try object(call("GET", "/v1/finance/summary")) }

    /// Every integration the Core knows and whether it is connected. The Core answers not_found when it has no secret store.
    public func connectors() throws -> [String: Any] { try object(call("GET", "/v1/connectors")) }
    public func connect(connector id: String, address: String, token: String) throws -> [String: Any] { try object(call("POST", "/v1/connectors/\(id)/connect", ["fields": ["address": address, "token": token]])) }
    public func check(connector id: String) throws -> [String: Any] { try object(call("POST", "/v1/connectors/\(id)/check", [:])) }
    public func disconnect(connector id: String) throws -> [String: Any] { try object(call("POST", "/v1/connectors/\(id)/disconnect", [:])) }

    /// The sites the owner allows the isolated browser to open, and reading one page on an allowed site as untrusted text. The Core answers not_found when it has no browser.
    public func webHosts() throws -> [String: Any] { try object(call("GET", "/v1/web/hosts")) }
    public func addWebHost(_ host: String) throws -> [String: Any] { try object(call("POST", "/v1/web/hosts", ["host": host])) }
    public func removeWebHost(_ host: String) throws -> [String: Any] { try object(call("POST", "/v1/web/hosts/remove", ["host": host])) }
    public func readWebPage(_ url: String) throws -> [String: Any] { try object(call("POST", "/v1/web/read", ["url": url])) }

    /// The owner's review of calendar, finance and health, run by the Core's orchestrator over code agents.
    public func review() throws -> [String: Any] { try object(call("GET", "/v1/review")) }

    /// The installed app version and whether a rollback is possible. The Core answers not_found when it does not manage its own install.
    public func updateStatus() throws -> [String: Any] { try object(call("GET", "/v1/app/updates")) }
    /// Install a signed release from a folder the owner chose. A refusal comes back with its reason and changes nothing.
    public func installUpdate(folder: String) throws -> [String: Any] { try object(call("POST", "/v1/app/updates/install", ["folder": folder])) }
    public func rollbackUpdate() throws -> [String: Any] { try object(call("POST", "/v1/app/updates/rollback", [:])) }

    /// Backups: the destination, schedule, retention and last outcome. The Core answers not_found when it has no backup engine.
    public func backupStatus() throws -> [String: Any] { try object(call("GET", "/v1/backup")) }
    /// Set any of the destination folder, the daily hour (0-23) and how many verified backups to keep. A refused folder comes back with its code and changes nothing.
    public func setBackup(_ settings: [String: Any]) throws -> [String: Any] { try object(call("POST", "/v1/backup/settings", settings)) }
    public func backupNow() throws -> [String: Any] { try object(call("POST", "/v1/backup/run", [:])) }
    public func verifyBackupNow() throws -> [String: Any] { try object(call("POST", "/v1/backup/verify", [:])) }

    public func briefingSchedule() throws -> BriefingScheduleStatus {
        try BriefingScheduleStatus(response: object(call("GET", "/v1/briefing")))
    }

    public func latestBriefing() throws -> Briefing? {
        try Briefing.decodeLatest(object(call("GET", "/v1/briefing")))
    }

    public func setBriefingSchedule(_ schedule: BriefingSchedule?) throws -> BriefingScheduleStatus {
        let value: Any = schedule?.requestBody as Any? ?? NSNull()
        let status = try BriefingScheduleStatus(response: object(call("POST", "/v1/briefing/schedule", ["schedule": value])))
        guard status.schedule == schedule else { throw AtlasError.core(code: "internal_error") }
        return status
    }

    public func sourceWatchers() throws -> [SourceWatcher] {
        try SourceWatcher.decodeList(object(call("GET", "/v1/watchers")))
    }

    public func updateSourceWatcher(_ id: String, change: SourceWatcherChange) throws -> [SourceWatcher] {
        var body = change.requestBody
        body["watcher_id"] = id
        let watchers = try SourceWatcher.decodeList(object(call("POST", "/v1/watchers/settings", body)))
        guard let watcher = watchers.first(where: { $0.id == id }), change.isConfirmed(by: watcher) else {
            throw AtlasError.core(code: "internal_error")
        }
        return watchers
    }

    /// The owner's governed memory (owner client only). The Core answers not_found when it keeps no memory.
    public func remember(_ text: String, options: [String: Any] = [:]) throws -> [String: Any] {
        var body = options
        body["text"] = text
        return try object(call("POST", "/v1/memory/remember", body))
    }
    public func searchMemory(_ query: String, sourceId: String? = nil) throws -> [String: Any] {
        var body: [String: Any] = ["query": query]
        if let sourceId { body["source_id"] = sourceId }
        return try object(call("POST", "/v1/memory/search", body))
    }
    /// Correct a memory against the version the owner saw; the earlier value stays in its history.
    public func correctMemory(_ memoryId: String, expectedVersion: Int, text: String) throws -> [String: Any] {
        try object(call("POST", "/v1/memory/correct", ["memory_id": memoryId, "expected_version": expectedVersion, "text": text]))
    }
    /// Set when a memory is forgotten (an ISO 8601 time with its offset), or nil to keep it until it is deleted.
    public func setMemoryExpiry(_ memoryId: String, expectedVersion: Int, expiresAt: String?) throws -> [String: Any] {
        let expiry: Any = expiresAt ?? NSNull()
        return try object(call("POST", "/v1/memory/expiry", ["memory_id": memoryId, "expected_version": expectedVersion, "expires_at": expiry]))
    }
    public func deleteMemory(_ memoryIds: [String]) throws -> [String: Any] { try object(call("POST", "/v1/memory/delete", ["memory_ids": memoryIds])) }
    public func memoryDeletions() throws -> [String: Any] { try object(call("GET", "/v1/memory/deletions")) }

    /// Health readings summarised by the Core from the owner's Health records (only under a Health grant).
    public func healthSummary() throws -> [String: Any] { try object(call("GET", "/v1/health/summary")) }

    /// The owner's own records of one domain (calendar, contacts or notes).
    public func records(_ domain: String) throws -> [String: Any] { try object(call("GET", "/v1/records/\(domain)")) }

    /// What Atlas keeps on this Mac by category, the free space, the pressure level and what Atlas does about it (owner client only; UC-044, UC-L24).
    public func storage() throws -> [String: Any] { try object(call("GET", "/v1/storage")) }
    /// The owner's kept notifications (content-free) and each category's switch; mark one read, dismiss one, or turn a category on or off (UC-L25).
    public func notifications() throws -> [String: Any] { try object(call("GET", "/v1/notifications")) }
    public func readNotification(_ id: String) throws -> [String: Any] { try object(call("POST", "/v1/notifications/read", ["notification_id": id])) }
    public func dismissNotification(_ id: String) throws -> [String: Any] { try object(call("POST", "/v1/notifications/dismiss", ["notification_id": id])) }
    public func setNotificationCategory(_ category: String, on: Bool) throws -> [String: Any] { try object(call("POST", "/v1/notifications/preferences", ["category": category, "on": on])) }

    /// What Atlas can do now, computed by the Core from its real parts (UC-032).
    public func capabilities() throws -> [String: Any] { try object(call("GET", "/v1/capabilities")) }

    /// What needs the owner's attention, computed by the Core from the owner's own records.
    public func attention() throws -> [[String: Any]] { (try object(call("GET", "/v1/attention")))["items"] as? [[String: Any]] ?? [] }

    /// What changed since the owner last looked (UC-005), and marking exactly that summary as seen. Owner client only.
    public func changes() throws -> ChangeSummary? { ChangeSummary(try object(call("GET", "/v1/changes"))) }
    public func markChangesSeen(_ shown: ChangeSummary) throws -> ChangeSummary? { ChangeSummary(try object(call("POST", "/v1/changes/seen", shown.seenRequest))) }

    public func changesPage(after cursor: String?) throws -> ChangePage {
        let value: Any = cursor as Any? ?? NSNull()
        guard let result = ChangePage(try object(call("POST", "/v1/changes/page", ["cursor": value]))) else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    public func acknowledgeChanges(_ page: ChangePage) throws -> ChangeSummary {
        guard let receipt = page.receipt else { throw AtlasError.core(code: "conflict") }
        var request = page.summary.seenRequest
        request["seen_receipt"] = receipt
        guard let result = ChangeSummary(try object(call("POST", "/v1/changes/seen", request))) else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    /// Library search over the enabled sources: results plus how much of each source has been read.
    public func librarySearch(_ query: String, scope: [String]) throws -> [String: Any] { try object(call("POST", "/v1/library/search", ["query": query, "scope": scope])) }

    /// The owner's conversation history (owner client only): past questions, pinned first then newest first; `query` matches the question text, `scope` is active, archived or all.
    public func conversations(query: String, scope: String) throws -> [String: Any] { try object(call("POST", "/v1/conversations/search", ["query": query, "view": scope])) }
    /// Pin, unpin, archive, unarchive or delete one conversation. Delete removes it from the Core for good.
    public func changeConversation(_ taskID: String, change: String) throws -> [String: Any] { try object(call("POST", "/v1/conversations/change", ["task_id": taskID, "change": change])) }

    /// Paired devices (owner only), a pairing offer for a new device, and revocation.
    public func devices() throws -> [[String: Any]] { (try object(call("GET", "/v1/devices")))["devices"] as? [[String: Any]] ?? [] }
    public func openPairingOffer() throws -> [String: Any] { try object(call("POST", "/v1/devices/offer", [:])) }
    public func revokeDevice(_ deviceID: String) throws -> Bool { (try object(call("POST", "/v1/devices/revoke", ["device_id": deviceID])))["revoked"] as? Bool ?? false }
}
