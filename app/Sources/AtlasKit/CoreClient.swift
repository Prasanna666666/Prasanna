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
        return try callBytes(method, target, data, signed: signed)
    }

    private func callBytes(_ method: String, _ target: String, _ data: Data, signed: Bool = true) throws -> Any {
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
        try submitQuestion(question: question, scope: scope, target: "/v1/tasks")
    }

    public func askSpecialists(question: String, scope: [String]) throws -> String {
        try submitQuestion(question: question, scope: scope, target: "/v1/ask/specialists")
    }

    public func specialistReceipt(_ taskID: String) throws -> [String: Any] {
        try object(call("GET", "/v1/tasks/\(taskID)/specialists"))
    }

    private func submitQuestion(question: String, scope: [String], target: String) throws -> String {
        let data = try JSONSerialization.data(withJSONObject: [
            "objective": question, "source_scope": scope, "budget": ["max_seconds": 120, "max_retries": 1],
            "idempotency_key": UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        ])
        func submit() throws -> String {
            let record = try object(callBytes("POST", target, data))
            guard let id = record["task_id"] as? String, !id.isEmpty else { throw AtlasError.core(code: "internal_error") }
            return id
        }
        // The socket may close after Core saved the task but before its ID arrived.
        // Retry only once, with a fresh signature but byte-for-byte identical intent.
        do { return try submit() }
        catch AtlasError.local { return try submit() }
    }

    /// A signed request that asks for nothing: it fails with `forbidden` only when this client has been revoked. It must be a 1.1 route: the Core never negotiates `/v1/version` (it is handled and verified
    /// as 1.0), so a 1.1-signed request there is refused as `unauthenticated` before revocation is even looked at. The Core checks identity and revocation before routing, so any enrolled client may call this. It returns empty index status to a paired device; the probe ignores the body. If this route ever gains a source or role check, confirmation of a
    /// revocation must move to a dedicated signed endpoint with a minimal answer first: a route-level refusal of a valid pairing must never erase the device.
    public func probe() throws { _ = try call("GET", "/v1/index/status") }
    public func phoneTaskStatus(_ taskID: String) throws -> PhoneAnswerWait.Status {
        let record = try object(call("GET", "/v1/tasks/\(taskID)"))
        guard record["task_id"] as? String == taskID, let state = record["state"] as? String else { throw AtlasError.core(code: "internal_error") }
        return PhoneAnswerWait.Status(state: state, reason: record["terminal_reason"] as? String)
    }

    public func state(_ taskID: String) throws -> String { try object(call("GET", "/v1/tasks/\(taskID)"))["state"] as? String ?? "failed" }
    public func cancel(_ taskID: String) throws { _ = try call("POST", "/v1/tasks/\(taskID)/cancel") }
    public func answer(_ taskID: String) throws -> [String: Any] { try object(call("GET", "/v1/tasks/\(taskID)/answer")) }
    /// UC-L08: why a finished task ended (its record's `terminal_reason`), and, when the model was not available, what Atlas found for it (no answer was written).
    public func failureReason(_ taskID: String) throws -> String? { try object(call("GET", "/v1/tasks/\(taskID)"))["terminal_reason"] as? String }
    public func searchOnly(_ taskID: String) throws -> [String: Any] { try object(call("GET", "/v1/tasks/\(taskID)/found")) }
    public func passage(_ taskID: String, index: Int) throws -> String { try object(call("GET", "/v1/tasks/\(taskID)/citations/\(index)"))["text"] as? String ?? "" }
    /// UC-007: one citation with where it is in its source, which version of the source it is and why the answer rests on it (a `PassageText`).
    public func citation(_ taskID: String, index: Int) throws -> [String: Any] { try object(call("GET", "/v1/tasks/\(taskID)/citations/\(index)")) }
    public func citationContext(_ taskID: String, index: Int) throws -> [String: Any] {
        try object(call("GET", "/v1/tasks/\(taskID)/citations/\(index)?context=1"))
    }

    public func standalonePublicSearch(_ draft: String) throws -> PublicResearch {
        guard let query = PublicResearch.query(draft) else { throw AtlasError.core(code: "invalid_request") }
        let body = try object(call("POST", "/v1/web/search", ["query": query]))
        guard let result = PublicResearch(body) else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    public func compute(kind: String, args: [String], explain: Bool = false) throws -> [String: Any] {
        var request: [String: Any] = ["kind": kind, "args": args]
        if explain { request["explain"] = true }
        return try object(call("POST", "/v1/compute", request))
    }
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
    public func sourceAccessHistory() throws -> [String: Any] { try object(call("GET", "/v1/consent/history")) }
    public func consent() throws -> [String: Any] { try object(call("GET", "/v1/consent")) }
    public func enable(_ sources: [String]) throws -> [String: Any] { try object(call("POST", "/v1/consent", ["sources": sources])) }
    public func withdraw(grantID: String) throws -> [String: Any] { try object(call("DELETE", "/v1/consent/\(grantID)")) }
    public func indexStatus() throws -> [String: Any] { try object(call("GET", "/v1/index/status")) }

    public func documentScanBudget(limit: Int? = nil, expectedGrant: String) throws -> DocumentScanBudget {
        let path = "/v1/index/document-budget"
        let raw: [String: Any]
        if let limit {
            raw = try object(call("POST", path, ["limit": limit, "grant_id": expectedGrant]))
        } else {
            raw = try object(call("GET", path))
        }
        guard let budget = DocumentScanBudget(raw, requested: limit) else { throw AtlasError.core(code: "internal_error") }
        return budget
    }

    public func unreadableFiles() throws -> UnreadableFileList {
        guard let result = UnreadableFileList(try object(call("GET", "/v1/index/unreadable"))) else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    public func unreadablePage(source: String, cursor: String?) throws -> UnreadableFileList {
        var request = ["source_type": source]
        if let cursor { request["cursor"] = cursor }
        let raw = try object(call("POST", "/v1/index/unreadable/page", request))
        guard let page = UnreadableFileList.paged(raw, source: source, request: cursor) else { throw AtlasError.core(code: "internal_error") }
        return page
    }

    public func searchDocumentOCRDrafts(_ query: String) throws -> [DocumentOCRDraft] {
        guard DocumentOCRDraft.accepts(query) else { throw AtlasError.core(code: "invalid_request") }
        return try DocumentOCRDraft.parse(object(call("POST", "/v1/library/scan-drafts", ["query": query, "scope": ["documents"]])))
    }

    public func changeDocumentOCRReview(_ file: UnreadableFileRow, page: Int, digest: String, reviewed: Bool) throws {
        guard let version = file.scanVersion, file.reviewPages.contains(page) else { throw AtlasError.core(code: "invalid_request") }
        let reply = try object(call("POST", "/v1/library/scan-drafts/review",
                                    ["file_id": file.id, "page": page, "expected_version": version,
                                     "draft_digest": digest, "reviewed": reviewed]))
        guard reply["reviewed"] as? Bool == reviewed else { throw AtlasError.core(code: "internal_error") }
    }

    public func readIndexedPDFForLocalScan(_ file: UnreadableFileRow, page: Int, prepare: Bool = false) throws -> IndexedPDFScanInput {
        guard file.canPreviewPageImage, file.reviewPages.contains(page), let version = file.scanVersion
        else { throw AtlasError.core(code: "invalid_request") }
        var request: [String: Any] = ["file_id": file.id, "page": page, "expected_version": version]
        if prepare { request["prepare"] = true }
        let reply = try object(call("POST", "/v1/index/unreadable/scan-input", request))
        return try IndexedPDFScanInput.parse(reply, file: file, page: page)
    }

    public func retryUnreadableFile(_ id: String) throws {
        let reply = try object(call("POST", "/v1/index/unreadable/retry", ["file_id": id]))
        guard reply["state"] as? String == "queued", reply["file_id"] as? String == id else {
            throw AtlasError.core(code: "internal_error")
        }
    }

    public func identifyUnreadableFile(_ id: String) throws -> String {
        guard UnreadableFileList.validID(id) else { throw AtlasError.core(code: "invalid_request") }
        let response = try object(call("GET", "/v1/index/unreadable/\(id)"))
        guard response["file_id"] as? String == id, let path = response["relative_path"] as? String, !path.isEmpty,
              !path.hasPrefix("/"), !path.split(separator: "/").contains("..") else { throw AtlasError.core(code: "internal_error") }
        return path
    }

    /// Propose one typed action as the owner. The answer is done, needs_approval (with the exact payload and an approval id), refused or failed.
    static func approvedActionKey(_ approvalID: String) -> String {
        SHA256.hash(data: Data(("atlas-approved-action:" + approvalID).utf8))
            .map { String(format: "%02x", $0) }.joined()
    }

    public func act(_ action: String, payload: [String: Any], approvalID: String? = nil) throws -> [String: Any] {
        let key = approvalID.map(Self.approvedActionKey) ?? UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        var body: [String: Any] = ["action": action, "payload": payload, "idempotency_key": key]
        if let approvalID { body["approval_id"] = approvalID }
        return try object(call("POST", "/v1/actions", body))
    }

    public func stopPreparation(_ draft: PreparationWorkflow) throws -> PreparationWorkflow.StopResult {
        let reply = try object(call("POST", "/v1/actions/workflow/preparation/stop", draft.stopBody))
        return (reply["status"] as? String).flatMap(PreparationWorkflow.StopResult.init(rawValue:)) ?? .unconfirmed
    }

    public func savePreparation(_ draft: PreparationWorkflow) throws -> PreparationWorkflow.Result {
        let raw = try object(call("POST", "/v1/actions/workflow/preparation", draft.body))
        return PreparationWorkflow.Result.parse(raw, expected: draft.expectedActions)
    }

    public func approve(approvalID: String) throws -> Bool { (try object(call("POST", "/v1/actions/approve", ["approval_id": approvalID])))["granted"] as? Bool ?? false }
    public func undo(actionID: String) throws -> [String: Any] { try object(call("POST", "/v1/actions/undo", ["action_id": actionID])) }
    public func declineApproval(_ approvalID: String) throws -> Bool {
        let result = try object(call("POST", "/v1/actions/approve", ["approval_id": approvalID, "decision": "decline"]))
        return (result["granted"] as? Bool) == false && (result["declined"] as? Bool) == true
    }
    public func reversibleWritePolicy(_ allow: Bool? = nil) throws -> Bool {
        let raw = try object(call(allow == nil ? "GET" : "POST", "/v1/actions/policy",
                                  allow.map { ["allow_reversible_writes": $0] }))
        guard let saved = raw["allow_reversible_writes"] as? Bool, allow.map({ $0 == saved }) ?? true
        else { throw AtlasError.core(code: "internal_error") }
        return saved
    }
    public func approvalHistory(_ query: String) throws -> ApprovalHistoryPage {
        try ApprovalHistoryPage(object(call("POST", "/v1/actions/decisions", ["query": query])))
    }

    public func pendingApprovals() throws -> PendingApprovalPage {
        try PendingApprovalPage(object(call("GET", "/v1/actions/pending")))
    }
    public func reviewPendingApproval(_ id: String) throws -> [String: Any] {
        try object(call("POST", "/v1/actions/pending/review", ["approval_id": id]))
    }

    public func actionReceipts() throws -> [String: Any] { try object(call("GET", "/v1/actions/receipts")) }
    public func actionReceiptPage(cursor: String?, actionID: String?) throws -> UndoJournalPage {
        guard cursor == nil || actionID == nil,
              cursor.map(UndoJournalPage.acceptsCursor) ?? true,
              actionID.map({ $0.range(of: #"\A[a-f0-9]{16}\z"#, options: .regularExpression) != nil }) ?? true
        else { throw AtlasError.core(code: "invalid_request") }
        var query = URLComponents()
        if let cursor { query.queryItems = [URLQueryItem(name: "cursor", value: cursor)] }
        if let actionID { query.queryItems = [URLQueryItem(name: "action_id", value: actionID)] }
        let path = "/v1/actions/receipts/page" + (query.percentEncodedQuery.map { "?" + $0 } ?? "")
        let body = try object(call("GET", path))
        return try UndoJournalPage.decode(body, requested: cursor)
    }

    /// UC-035: what one bulk change would do to each record, with the exact count. Nothing is written. `change` is find/replace for a rename or field/value for a field change.
    public func bulkPreview(domain: OwnDomain, kind: BulkKind, ids: [String], change: [String: String] = [:]) throws -> [String: Any] {
        var body: [String: Any] = ["domain": domain.rawValue, "kind": kind.rawValue, "ids": ids]
        for (key, value) in change { body[key] = value }
        return try object(call("POST", "/v1/actions/bulk/preview", body))
    }
    /// Run exactly the previewed set; the Core refuses, and writes nothing, if anything changed since the preview.
    public func bulkExecute(_ preview: BulkPreview) throws -> [String: Any] { try object(call("POST", "/v1/actions/bulk/execute", preview.executeBody)) }
    public func bulkStatus(_ id: String) throws -> [String: Any] {
        try object(call("POST", "/v1/actions/bulk/status", ["bulk_id": id]))
    }

    public func bulkUndo(bulkID: String) throws -> [String: Any] { try object(call("POST", "/v1/actions/bulk/undo", ["bulk_id": bulkID])) }

    /// Spending by month and category, computed by the Core from the owner's Finance records (only under a Finance grant).
    public func financeSummary() throws -> [String: Any] { try object(call("GET", "/v1/finance/summary")) }
    public func financeMonthEvidence(month: String, currency: String, cursor: String?) throws -> [String: Any] {
        var request = ["month": month, "currency": currency]
        if let cursor { request["cursor"] = cursor }
        return try object(call("POST", "/v1/finance/month-evidence", request))
    }
    public func financeArchive(_ archive: FinanceArchiveKind, cursor: String?) throws -> [String: Any] {
        var request = ["archive": archive.rawValue]
        if let cursor {
            guard FinanceArchivePage.matches(cursor) else { throw AtlasError.core(code: "invalid_request") }
            request["cursor"] = cursor
        }
        return try object(call("POST", "/v1/finance/archive", request))
    }
    public func saveFinanceEntry(_ entry: [String: String]) throws -> [String: Any] {
        try object(call("POST", "/v1/finance/entry", entry))
    }
    public func changeBillPayment(_ id: String, review: String, confirm: Bool) throws -> [String: Any] {
        try object(call("POST", "/v1/finance/bill-payment", ["id": id, "payment_review": review, "decision": confirm ? "confirm" : "clear"]))
    }
    public func removeFinanceEntry(_ id: String) throws -> [String: Any] {
        try object(call("POST", "/v1/finance/entry/remove", ["id": id]))
    }

    /// Every integration the Core knows and whether it is connected. The Core answers not_found when it has no secret store.
    private func directMail<T: Decodable>(_ path: String, _ provider: DirectMailProvider, _ body: [String: Any] = [:]) throws -> T {
        let reply = try object(call("POST", "/v1/provider-mail/\(provider.rawValue)/\(path)", body))
        return try JSONDecoder().decode(T.self, from: JSONSerialization.data(withJSONObject: reply))
    }

    private struct MailState: Decodable { let status: DirectMailStatus }
    private struct MailSignIn: Decodable { let authorization_url: String }

    public func directMailStatus(_ provider: DirectMailProvider) throws -> DirectMailStatus {
        let reply: MailState = try directMail("status", provider)
        return reply.status
    }

    public func beginDirectMail(_ provider: DirectMailProvider) throws -> URL {
        let reply: MailSignIn = try directMail("begin", provider)
        guard let url = provider.authorizationURL(reply.authorization_url) else { throw AtlasError.core(code: "invalid_request") }
        return url
    }

    public func disconnectDirectMail(_ provider: DirectMailProvider) throws -> DirectMailStatus {
        let reply: MailState = try directMail("disconnect", provider)
        return reply.status
    }

    public func searchDirectMail(_ provider: DirectMailProvider, phrase: String) throws -> DirectMailMatches {
        try directMail("search", provider, ["query": phrase])
    }

    public func previewDirectMail(_ provider: DirectMailProvider, ticket: String, position: Int) throws -> DirectMailOriginal {
        try directMail("preview", provider, ["ticket": ticket, "position": position])
    }

    public func directMailAttachments(_ provider: DirectMailProvider, ticket: String, position: Int,
                                      originalSHA: String, part: String? = nil, scanPage: Int? = nil) throws -> DirectMailAttachmentResult {
        var payload: [String: Any] = ["ticket": ticket, "position": position, "original_sha256": originalSHA]
        if let part { payload["part"] = part }
        if let scanPage { payload["scan_page"] = scanPage }
        return try directMail("attachments", provider, payload)
    }

    public func questionDirectMail(_ provider: DirectMailProvider, ticket: String, position: Int,
                                   originalSHA: String, question: String) throws -> DirectMailEvidence {
        try directMail("ask", provider, ["ticket": ticket, "position": position, "original_sha256": originalSHA, "question": question])
    }

    public func questionDirectMailDomain(_ provider: DirectMailProvider, ticket: String, position: Int, originalSHA: String,
                                         question: String, domain: PickedDomain, grantID: String,
                                         document: (text: String, digest: String)? = nil) throws -> ProviderDomainEvidence {
        var payload: [String: Any] = ["ticket": ticket, "position": position, "original_sha256": originalSHA,
                                      "question": question, "domain": domain.rawValue, "grant_id": grantID]
        if let document {
            payload["document_text"] = document.text
            payload["document_sha256"] = document.digest
        }
        return try directMail("ask-with-domain", provider, payload)
    }

    public func compareDirectMail(_ provider: DirectMailProvider, ticket: String, position: Int, mailSHA: String,
                                  text: String, documentSHA: String, question: String) throws -> DirectMailPairedEvidence {
        try directMail("compare", provider, ["ticket": ticket, "position": position, "original_sha256": mailSHA,
                                            "text": text, "document_sha256": documentSHA, "question": question])
    }

    public func askOfflineSample() throws -> OfflineSampleEvidence {
        let reply = try object(call("POST", "/v1/ask/offline-sample", [:]))
        return try JSONDecoder().decode(OfflineSampleEvidence.self, from: JSONSerialization.data(withJSONObject: reply))
    }

    public func questionPickedText(_ text: String, originalSHA: String, question: String) throws -> DirectMailEvidence {
        let reply = try object(call("POST", "/v1/picked-text/ask", ["text": text, "original_sha256": originalSHA, "question": question]))
        return try JSONDecoder().decode(DirectMailEvidence.self, from: JSONSerialization.data(withJSONObject: reply))
    }

    public func questionPickedDomain(_ text: String, originalSHA: String, question: String,
                                     domain: PickedDomain, grantID: String) throws -> PickedDomainEvidence {
        let reply = try object(call("POST", "/v1/picked-text/ask-with-domain", [
            "text": text, "original_sha256": originalSHA, "question": question, "domain": domain.rawValue, "grant_id": grantID
        ]))
        return try JSONDecoder().decode(PickedDomainEvidence.self, from: JSONSerialization.data(withJSONObject: reply))
    }

    public func connectors() throws -> [String: Any] { try object(call("GET", "/v1/connectors")) }
    public func connect(connector id: String, address: String, token: String) throws -> [String: Any] { try object(call("POST", "/v1/connectors/\(id)/connect", ["fields": ["address": address, "token": token]])) }
    public func check(connector id: String) throws -> [String: Any] { try object(call("POST", "/v1/connectors/\(id)/check", [:])) }
    public func disconnect(connector id: String) throws -> [String: Any] { try object(call("POST", "/v1/connectors/\(id)/disconnect", [:])) }

    public func protectConnection(_ id: String, path: String, phrase: String) throws -> [String: Any] {
        try object(call("POST", "/v1/connectors/protect", ["connector": id, "path": path, "passphrase": phrase]))
    }

    public func inspectProtectedConnection(path: String, phrase: String) throws -> [String: Any] {
        try object(call("POST", "/v1/connectors/inspect-protected", ["path": path, "passphrase": phrase]))
    }

    public func reconnectProtectedConnection(path: String, phrase: String, review: String, expectedAddress: String) throws -> [String: Any] {
        try object(call("POST", "/v1/connectors/reconnect-protected", ["path": path, "passphrase": phrase, "review_sha256": review, "address": expectedAddress]))
    }

    /// The sites the owner allows, and reading one page through checked public HTTPS as untrusted text.
    public func webHosts() throws -> [String: Any] { try object(call("GET", "/v1/web/hosts")) }
    public func addWebHost(_ host: String) throws -> [String: Any] { try object(call("POST", "/v1/web/hosts", ["host": host])) }
    public func removeWebHost(_ host: String) throws -> [String: Any] { try object(call("POST", "/v1/web/hosts/remove", ["host": host])) }
    public func readPublicNewsFeed(_ url: String) throws -> [String: Any] { try object(call("POST", "/v1/web/feed", ["url": url])) }
    public func previewMeteredXRead(account: String) throws -> [String: Any] {
        try object(call("POST", "/v1/interests/x-live/preview", ["account": account]))
    }

    public func readMeteredXPage(_ preview: XLivePreview, bearer: String) throws -> [String: Any] {
        try object(call("POST", "/v1/interests/x-live/read", ["account": preview.account, "ticket": preview.ticket,
                   "bearer": bearer, "credit_consent": "up_to_five_metered_post_reads"]))
    }

    public func searchWikipedia(query: String, requestID: UUID) throws -> [String: Any] {
        let key = requestID.uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        return try object(call("POST", "/v1/web/wikipedia/search", ["request_id": key, "query": query]))
    }

    public func stopWikipedia(requestID: UUID) throws {
        let key = requestID.uuidString.replacingOccurrences(of: "-", with: "").lowercased()
        _ = try object(call("POST", "/v1/web/wikipedia/stop", ["request_id": key]))
    }

    public func readWebPage(_ url: String, includeFormOutline: Bool = false) throws -> [String: Any] {
        var request: [String: Any] = ["url": url]
        if includeFormOutline { request["include_form_outline"] = true }
        return try object(call("POST", "/v1/web/read", request))
    }

    /// The owner's review of calendar, finance and health, run by the Core's orchestrator over code agents.
    public func review() throws -> [String: Any] { try object(call("GET", "/v1/review")) }

    /// The installed app version and whether a rollback is possible. The Core answers not_found when it does not manage its own install.
    public func updateStatus() throws -> [String: Any] { try object(call("GET", "/v1/app/updates")) }
    /// Install a signed release from a folder the owner chose. A refusal comes back with its reason and changes nothing.
    public func installUpdate(folder: String) throws -> [String: Any] { try object(call("POST", "/v1/app/updates/install", ["folder": folder])) }
    public func locateSelectedUpdate(version: String) throws -> [String: Any] {
        try object(call("POST", "/v1/app/updates/locate", ["version": version]))
    }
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

    public func markBriefingMail(_ sourceID: String, include: Bool) throws -> Bool {
        let response = try object(call("POST", "/v1/briefing/priority-mail", ["source_id": sourceID, "include": include]))
        return response["included"] as? Bool == include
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
    public func memorySource(_ id: String, version: Int) throws -> [String: Any] {
        try object(call("POST", "/v1/memory/source", ["memory_id": id, "version": version]))
    }

    public func searchMemory(_ query: String, sourceId: String? = nil) throws -> [String: Any] {
        var body: [String: Any] = ["query": query]
        if let sourceId { body["source_id"] = sourceId }
        return try object(call("POST", "/v1/memory/search", body))
    }
    public func searchMemoryCategory(_ query: String, category: MemoryCategory) throws -> [String: Any] {
        try object(call("POST", "/v1/memory/search", ["query": query, "category": category.rawValue]))
    }

    public func settingsMemoryPage(_ query: String, category: MemoryCategory?, cursor: String?) throws -> [String: Any] {
        var body: [String: Any] = ["query": query, "settings_page": true]
        if let category { body["category"] = category.rawValue }
        if let cursor { body["cursor"] = cursor }
        return try object(call("POST", "/v1/memory/search", body))
    }

    public func searchCurrentMemory(_ query: String) throws -> [String: Any] {
        try object(call("POST", "/v1/memory/search", ["query": query, "current_only": true]))
    }
    public func previewMemoryContext(_ question: String) throws -> [String: Any] {
        try object(call("POST", "/v1/memory/search", ["query": question, "current_only": true, "context_preview": true]))
    }

    public func taskMemoryContext(_ taskID: String) throws -> [String: Any] {
        try object(call("POST", "/v1/memory/search",
                        ["query": "", "task_id": taskID, "current_only": true, "context_preview": true]))
    }

    public func searchNamedMemory(_ topic: String) throws -> [String: Any] {
        try object(call("POST", "/v1/memory/search", ["query": topic, "current_only": true, "exact_topic": true]))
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
    public func setReviewedMemoryExpiry(_ memoryId: String, expectedVersion: Int, expiresAt: String?, priorExpiry: String?) throws -> [String: Any] {
        let expiry: Any = expiresAt ?? NSNull()
        let before: Any = priorExpiry ?? NSNull()
        return try object(call("POST", "/v1/memory/expiry", [
            "memory_id": memoryId, "expected_version": expectedVersion, "expires_at": expiry,
            "reviewed_expiry": ["expires_at": before],
        ]))
    }
    public func previewMemoryPrivacy(sourceID: String) throws -> MemoryPrivacyPreview {
        try MemoryPrivacyPreview(object(call("POST", "/v1/memory/privacy-preview", ["source_id": sourceID])), sourceID: sourceID)
    }
    public func deleteMemory(_ memoryIds: [String]) throws -> [String: Any] { try object(call("POST", "/v1/memory/delete", ["memory_ids": memoryIds])) }
    public func deleteReviewedMemory(_ preview: MemoryPrivacyPreview) throws -> [String: Any] {
        guard let source = preview.sourceID, let stamp = preview.snapshot else { throw AtlasError.core(code: "conflict") }
        return try object(call("POST", "/v1/memory/delete", [
            "memory_ids": preview.memoryIDs, "review": ["source_id": source, "snapshot": stamp]
        ]))
    }
    public func memoryDeletions() throws -> [String: Any] { try object(call("GET", "/v1/memory/deletions")) }

    /// Health readings summarised by the Core from the owner's Health records (only under a Health grant).
    public func healthSummary(period: HealthPeriod = .all) throws -> [String: Any] {
        let path = "/v1/health/summary"
        return try object(call("GET", period == .all ? path : path + "?days=\(period.rawValue)"))
    }

    /// The owner's own records of one domain (calendar, contacts or notes).
    public func previewLegacyPacking(path: String, place: String, start: String, key: String, sealed: Bool = false) throws -> [TripPacking.Item] {
        var request = ["path": path, "place": place, "start": start]
        if sealed || !key.isEmpty { request[sealed ? "vault_passphrase" : "key"] = key }
        return try TripPacking.importPreview(object(call("POST", "/v1/travel/packing-import/preview", request)))
    }

    public func records(_ domain: String, cursor: String? = nil) throws -> [String: Any] {
        let path = "/v1/records/\(domain)"
        guard let cursor else { return try object(call("GET", path)) }
        guard cursor.range(of: #"^(0|[1-9][0-9]{0,8}):[0-9a-f]{20}$"#, options: .regularExpression) != nil else {
            throw AtlasError.core(code: "invalid_request")
        }
        return try object(call("GET", path + "?cursor=\(cursor)"))
    }

    /// What Atlas keeps on this Mac by category, the free space, the pressure level and what Atlas does about it (owner client only; UC-044, UC-L24).
    public func saveHealthReading(_ reading: [String: String]) throws -> [String: Any] {
        try object(call("POST", "/v1/health/readings", reading))
    }
    public func wellnessPlan() throws -> WellnessPlan {
        try WellnessPlan.decode(object(call("GET", "/v1/health/wellness-plan")))
    }

    public func saveWellnessPlan(_ draft: WellnessPlan) throws -> WellnessPlan {
        guard draft.valid else { throw AtlasError.core(code: "invalid_request") }
        let result = try WellnessPlan.decode(object(call("POST", "/v1/health/wellness-plan", [
            "revision": draft.revision, "meals": draft.meals, "fitness": draft.fitness,
        ])))
        guard result.revision == draft.revision + 1 else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    public func medicationLog(before: String? = nil) throws -> [String: Any] {
        let path = "/v1/health/medication-log"
        guard let before else { return try object(call("GET", path)) }
        guard before.range(of: #"^[A-Za-z0-9._-]{8,120}$"#, options: .regularExpression) != nil
        else { throw AtlasError.core(code: "invalid_request") }
        return try object(call("GET", path + "?before=" + before))
    }
    public func saveMedicationNote(_ entry: [String: String]) throws -> [String: Any] {
        try object(call("POST", "/v1/health/medication-log", entry))
    }
    public func removeMedicationNote(_ id: String) throws -> [String: Any] {
        try object(call("POST", "/v1/health/medication-log/remove", ["id": id]))
    }

    public func importAppleHealthExport(path: String, first: String, last: String) throws -> AppleHealthImportReceipt {
        let data = try call("POST", "/v1/health/import/apple-export", ["path": path, "first": first, "last": last])
        let receipt = try JSONDecoder().decode(AppleHealthImportReceipt.self, from: JSONSerialization.data(withJSONObject: try object(data)))
        let amounts = [receipt.omitted.outsidePeriod, receipt.omitted.unsupported, receipt.omitted.unreadable]
        guard (0...20_000).contains(receipt.imported), (0...20_000).contains(receipt.duplicates),
              receipt.imported + receipt.duplicates <= 20_000, (0...96_000_000).contains(receipt.skipped),
              amounts.allSatisfy({ (0...96_000_000).contains($0) }), amounts.reduce(0, +) == receipt.skipped
        else { throw AtlasError.core(code: "internal_error") }
        return receipt
    }

    public func importHealthCSV(_ csv: String) throws -> Int {
        let response = try object(call("POST", "/v1/health/import-csv", ["csv": csv]))
        guard let imported = response["imported"] as? Int, let duplicates = response["duplicates"] as? Int,
              (0...250).contains(imported), (0...250).contains(duplicates), (1...250).contains(imported + duplicates) else {
            throw AtlasError.core(code: "internal_error")
        }
        return imported
    }
    public func reportHostPressure(_ level: String) throws {
        let response = try object(call("POST", "/v1/app/host-pressure", ["pressure": level]))
        guard response["pressure"] as? String == level else { throw AtlasError.core(code: "internal_error") }
    }

    public func diagnostics() throws -> [String: Any] { try object(call("GET", "/v1/diagnostics")) }
    public func rebuildIndex(_ source: String) throws -> [String: Any] {
        try object(call("POST", "/v1/storage/rebuild-index", ["source_type": source]))
    }
    public func heatingSchedule() throws -> HomeScheduleStatus {
        try JSONDecoder().decode(HomeScheduleStatus.self, from: JSONSerialization.data(withJSONObject: object(call("GET", "/v1/home/heating-schedule"))))
    }

    public func armHeatingSchedule(_ plan: HeatingPlan, device: HomeDeviceReport.Device) throws -> HomeScheduleStatus {
        guard let body = plan.scheduleBody(device: device.id, version: device.version) else { throw AtlasError.core(code: "invalid_request") }
        return try JSONDecoder().decode(HomeScheduleStatus.self, from: JSONSerialization.data(withJSONObject: object(call("POST", "/v1/home/heating-schedule", body))))
    }

    public func stopHeatingSchedule(_ id: String) throws -> HomeScheduleStatus {
        try JSONDecoder().decode(HomeScheduleStatus.self, from: JSONSerialization.data(withJSONObject: object(call("POST", "/v1/home/heating-schedule/stop", ["program_id": id]))))
    }

    public func photoTimeline(month: String = "", kind: String = "", favourites: Bool = false, cursor: String? = nil, item: String? = nil, takenAt: Date? = nil) throws -> [String: Any] {
        guard month.isEmpty || month.range(of: #"^[0-9]{4}-(0[1-9]|1[0-2])$"#, options: .regularExpression) != nil,
              ["", "photo", "video"].contains(kind) else { throw AtlasError.core(code: "invalid_request") }
        var query: [String] = []
        if !month.isEmpty { query.append("month=" + month) }
        if !kind.isEmpty { query.append("kind=" + kind) }
        if favourites { query.append("favourite=true") }
        if let cursor {
            guard item == nil, cursor.range(of: #"\A(0|[1-9][0-9]{0,3}):[a-f0-9]{64}\z"#, options: .regularExpression) != nil
            else { throw AtlasError.core(code: "invalid_request") }
            query.append("cursor=" + cursor)
        }
        if let item {
            guard item.range(of: #"\Ap[0-9a-f]{24}\z"#, options: .regularExpression) != nil else { throw AtlasError.core(code: "invalid_request") }
            query.append("item=" + item)
        }
        if let takenAt {
            guard item != nil, cursor == nil else { throw AtlasError.core(code: "invalid_request") }
            let stamp = ISO8601DateFormatter().string(from: takenAt)
            guard stamp.range(of: #"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"#, options: .regularExpression) != nil
            else { throw AtlasError.core(code: "invalid_request") }
            query.append("at=" + stamp)
        }
        return try object(call("GET", "/v1/photos/timeline" + (query.isEmpty ? "" : "?" + query.joined(separator: "&"))))
    }
    public func storage() throws -> [String: Any] { try object(call("GET", "/v1/storage")) }
    /// The owner's kept notifications (content-free) and each category's switch; mark one read, dismiss one, or turn a category on or off (UC-L25).
    public func notifications() throws -> [String: Any] { try object(call("GET", "/v1/notifications")) }
    public func readNotification(_ id: String) throws -> [String: Any] { try object(call("POST", "/v1/notifications/read", ["notification_id": id])) }
    public func dismissNotification(_ id: String) throws -> [String: Any] { try object(call("POST", "/v1/notifications/dismiss", ["notification_id": id])) }
    public func setNotificationCategory(_ category: String, on: Bool) throws -> [String: Any] { try object(call("POST", "/v1/notifications/preferences", ["category": category, "on": on])) }

    /// Hand the Core the selected bytes exactly as read, so strict JSON validation sees duplicate fields.
    public func shoppingPurchasePreview(_ quoteID: String) throws -> PurchasePreview {
        let response = try object(call("POST", "/v1/shopping/purchase-preview", ["quote_id": quoteID]))
        return try JSONDecoder().decode(PurchasePreview.self, from: JSONSerialization.data(withJSONObject: response))
    }

    public func travelBookingPlan(_ plan: TravelBookingPlan, applying review: TravelBookingPlanResult.Review? = nil) throws -> TravelBookingPlanResult {
        var body = plan.requestBody
        if let review {
            body["approval_id"] = review.id
            body["review_stamp"] = review.stamp
        }
        let route = review == nil ? "/v1/actions/workflow/travel/preview" : "/v1/actions/workflow/travel/apply"
        let response = try object(call("POST", route, body))
        return try JSONDecoder().decode(TravelBookingPlanResult.self, from: JSONSerialization.data(withJSONObject: response))
    }

    public func travelBookingPreview(_ quoteID: String) throws -> TravelBookingPreview {
        let response = try object(call("POST", "/v1/travel/booking-preview", ["quote_id": quoteID]))
        return try JSONDecoder().decode(TravelBookingPreview.self, from: JSONSerialization.data(withJSONObject: response))
    }

    public func compareTrips(_ quotes: Data) throws -> TripComparison {
        try TripComparison.decode(JSONSerialization.data(withJSONObject: object(callBytes("POST", "/v1/travel/compare", quotes))))
    }

    public func reconcileStatement(_ data: Data) throws -> StatementReconciliation {
        let response = try object(callBytes("POST", "/v1/finance/statement-reconcile", data))
        return try JSONDecoder().decode(StatementReconciliation.self, from: JSONSerialization.data(withJSONObject: response))
    }

    public func savedPortfolio() throws -> SavedPortfolio {
        try JSONDecoder().decode(SavedPortfolio.self, from: JSONSerialization.data(withJSONObject: object(call("GET", "/v1/finance/portfolio/saved"))))
    }

    public func savePortfolio(_ bytes: Data, revision: Int, review: String) throws -> SavedPortfolio {
        guard (0...999_999_999).contains(revision),
              review.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil else { throw AtlasError.core(code: "invalid_request") }
        let target = "/v1/finance/portfolio/saved?revision=\(revision)&review=\(review)"
        return try JSONDecoder().decode(SavedPortfolio.self, from: JSONSerialization.data(withJSONObject: object(callBytes("POST", target, bytes))))
    }

    public func clearSavedPortfolio(revision: Int) throws -> SavedPortfolio {
        try JSONDecoder().decode(SavedPortfolio.self, from: JSONSerialization.data(withJSONObject: object(call("POST", "/v1/finance/portfolio/saved/clear", ["revision": revision]))))
    }

    public func sportsCentre(_ question: String, localSnapshot: Data? = nil) throws -> SportsCentreReport {
        var request = ["question": question]
        if let localSnapshot { request["local_snapshot"] = localSnapshot.base64EncodedString() }
        let reply = try object(call("POST", "/v1/interests/sports-centre", request))
        return try JSONDecoder().decode(SportsCentreReport.self, from: JSONSerialization.data(withJSONObject: reply))
    }

    public func connectedPortfolio() throws -> ConnectedPortfolio {
        let reply = try object(call("GET", "/v1/investments/connected"))
        return try JSONDecoder().decode(ConnectedPortfolio.self, from: JSONSerialization.data(withJSONObject: reply)).verified()
    }

    public func portfolioPreview(_ document: Data) throws -> PortfolioPreview {
        try JSONDecoder().decode(PortfolioPreview.self, from: JSONSerialization.data(withJSONObject: object(callBytes("POST", "/v1/finance/portfolio/preview", document))))
    }

    public func resolveLocalTime(_ minute: String, zone: String) throws -> LocalTimePreview {
        let response = try object(call("POST", "/v1/calendar/resolve-local-time", ["local_minute": minute, "time_zone": zone]))
        return try JSONDecoder().decode(LocalTimePreview.self, from: JSONSerialization.data(withJSONObject: response))
    }

    public func ingredientCheck(label: String, exclusions: [String]) throws -> IngredientCheck {
        let response = try object(call("POST", "/v1/health/ingredient-check", ["label": label, "exclusions": exclusions]))
        let result = try JSONDecoder().decode(IngredientCheck.self, from: JSONSerialization.data(withJSONObject: response))
        guard !result.suitabilityConfirmed else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    public func localGoalPreview(goal: String, scope: [String],
                                 document: (text: String, digest: String)? = nil, financeGrantID: String? = nil,
                                 photo: (text: String, digest: String)? = nil) throws -> [String: Any] {
        var request: [String: Any] = ["goal": goal, "source_scope": scope]
        if let document {
            request["document_text"] = document.text
            request["document_sha256"] = document.digest
        }
        if let photo {
            request["photo_text"] = photo.text
            request["photo_sha256"] = photo.digest
        }
        if let financeGrantID { request["finance_grant_id"] = financeGrantID }
        return try object(call("POST", "/v1/goals/preview", request))
    }

    public func selectedMailAttachmentAccess(_ enabled: Bool? = nil) throws -> SelectedMailAttachmentAccess {
        let target = "/v1/mail/attachments/access"
        if let enabled {
            return try SelectedMailAttachmentAccess.decode(object(call("POST", target, ["enabled": enabled])))
        }
        return try SelectedMailAttachmentAccess.decode(object(call("GET", target)))
    }

    public func beginSelectedMailAttachmentReview(sourceID: String, expectedBody: String) throws -> SelectedMailAttachmentChoices {
        guard sourceID.range(of: #"\Am[a-f0-9]{24}\z"#, options: .regularExpression) != nil,
              expectedBody.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil
        else { throw AtlasError.core(code: "invalid_request") }
        let body = ["source_id": sourceID, "expected_body": expectedBody]
        return try SelectedMailAttachmentChoices.decode(object(call("POST", "/v1/mail/attachments/review", body)))
    }

    public func previewSelectedMailAttachment(_ review: SelectedMailAttachmentChoices, choice: SelectedMailAttachmentChoices.Choice) throws -> SelectedMailAttachmentPreview {
        guard choice.valid, review.choices.contains(choice),
              review.ticket.range(of: #"\A[a-f0-9]{32}\z"#, options: .regularExpression) != nil
        else { throw AtlasError.core(code: "invalid_request") }
        let body: [String: Any] = ["ticket": review.ticket, "path": choice.path]
        return try SelectedMailAttachmentPreview.decode(object(call("POST", "/v1/mail/attachments/preview", body)), choice: choice)
    }

    public func searchSelectedMailAttachmentPreviews(_ review: SelectedMailAttachmentChoices,
                                                     choices: [SelectedMailAttachmentChoices.Choice], query: String) throws -> SelectedMailAttachmentSearch {
        let literal = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let paths = choices.map(\.path)
        guard (1...3).contains(choices.count), Set(paths).count == choices.count,
              choices.allSatisfy({ $0.valid && review.choices.contains($0) }),
              review.ticket.range(of: #"\A[a-f0-9]{32}\z"#, options: .regularExpression) != nil,
              (1...120).contains(literal.unicodeScalars.count),
              !literal.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
        else { throw AtlasError.core(code: "invalid_request") }
        let body: [String: Any] = ["ticket": review.ticket, "paths": paths, "query": literal]
        return try SelectedMailAttachmentSearch.decode(object(call("POST", "/v1/mail/attachments/search-preview", body)), choices: choices)
    }

    public func readSelectedMailAttachmentScan(_ review: SelectedMailAttachmentChoices,
                                               choice: SelectedMailAttachmentChoices.Choice, page: Int?) throws -> SelectedMailAttachmentScanInput {
        guard choice.valid, review.choices.contains(choice),
              review.ticket.range(of: #"\A[a-f0-9]{32}\z"#, options: .regularExpression) != nil,
              page.map({ (1...2000).contains($0) }) ?? true else { throw AtlasError.core(code: "invalid_request") }
        var body: [String: Any] = ["ticket": review.ticket, "path": choice.path]
        if let page { body["page"] = page }
        return try SelectedMailAttachmentScanInput.decode(object(call("POST", "/v1/mail/attachments/scan-input", body)), choice: choice, ticket: review.ticket, page: page)
    }

    public func closeSelectedMailAttachmentReview(_ review: SelectedMailAttachmentChoices) throws {
        guard review.ticket.range(of: #"\A[a-f0-9]{32}\z"#, options: .regularExpression) != nil
        else { throw AtlasError.core(code: "invalid_request") }
        let response = try object(call("POST", "/v1/mail/attachments/close", ["ticket": review.ticket]))
        guard response["closed"] as? Bool == true else { throw AtlasError.core(code: "internal_error") }
    }

    public func beginMailboxAttachmentSearch(_ query: String) throws -> MailboxAttachmentScope {
        let literal = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...120).contains(literal.unicodeScalars.count),
              !literal.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
        else { throw AtlasError.core(code: "invalid_request") }
        let body: [String: Any] = ["query": literal, "confirm_indexed_mailbox": true]
        return try MailboxAttachmentScope.decode(object(call("POST", "/v1/mail/attachments/mailbox-search/begin", body)))
    }

    public func pageMailboxAttachmentSearch(_ scope: MailboxAttachmentScope, offset: Int, query: String) throws -> MailboxAttachmentPage {
        guard (0..<scope.indexedMessages).contains(offset) else { throw AtlasError.core(code: "invalid_request") }
        let body: [String: Any] = ["ticket": scope.ticket, "offset": offset, "query": query]
        return try MailboxAttachmentPage.decode(
            object(call("POST", "/v1/mail/attachments/mailbox-search/page", body)), scope: scope, offset: offset
        )
    }

    public func previewMailboxAttachment(
        _ scope: MailboxAttachmentScope, message: MailboxAttachmentPage.Message, part: SelectedMailAttachmentSearch.Part
    ) throws -> SelectedMailAttachmentPreview {
        guard (message.parts + message.scans).contains(part) else { throw AtlasError.core(code: "invalid_request") }
        let choice = SelectedMailAttachmentChoices.Choice(path: part.path, name: part.name)
        let body: [String: Any] = ["ticket": scope.ticket, "source_id": message.sourceID, "body_version": message.bodyVersion,
                                   "message_sha256": message.messageDigest, "path": part.path]
        return try SelectedMailAttachmentPreview.decode(
            object(call("POST", "/v1/mail/attachments/mailbox-search/preview", body)), choice: choice
        )
    }

    public func readMailboxAttachmentScan(
        _ scope: MailboxAttachmentScope, message: MailboxAttachmentPage.Message,
        part: SelectedMailAttachmentSearch.Part, page: Int?
    ) throws -> SelectedMailAttachmentScanInput {
        guard (message.parts + message.scans).contains(part), page.map({ (1...2000).contains($0) }) ?? true
        else { throw AtlasError.core(code: "invalid_request") }
        var body: [String: Any] = ["ticket": scope.ticket, "source_id": message.sourceID, "body_version": message.bodyVersion,
                                   "message_sha256": message.messageDigest, "path": part.path]
        if let page { body["page"] = page }
        let choice = SelectedMailAttachmentChoices.Choice(path: part.path, name: part.name)
        return try SelectedMailAttachmentScanInput.decode(
            object(call("POST", "/v1/mail/attachments/mailbox-search/scan-input", body)), choice: choice,
            ticket: scope.ticket, page: page
        )
    }

    public func askMailboxAttachment(
        _ scope: MailboxAttachmentScope, message: MailboxAttachmentPage.Message,
        part: SelectedMailAttachmentSearch.Part, question: String
    ) throws -> MailboxAttachmentAnswer {
        let prompt = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard message.parts.contains(part), (1...400).contains(prompt.unicodeScalars.count) else {
            throw AtlasError.core(code: "invalid_request")
        }
        let body: [String: Any] = ["ticket": scope.ticket, "source_id": message.sourceID, "body_version": message.bodyVersion,
                                   "message_sha256": message.messageDigest, "path": part.path, "question": prompt]
        return try MailboxAttachmentAnswer.decode(
            object(call("POST", "/v1/mail/attachments/mailbox-search/ask", body)), scope: scope
        )
    }

    public func closeMailboxAttachmentSearch(_ scope: MailboxAttachmentScope) throws {
        let result = try object(call("POST", "/v1/mail/attachments/mailbox-search/close", ["ticket": scope.ticket]))
        guard result["closed"] as? Bool == true else { throw AtlasError.core(code: "internal_error") }
    }

    public func spaceItems(_ space: ContextSpace) throws -> SpaceWorkContext {
        try SpaceWorkContext.decode(object(call("GET", "/v1/spaces/items?space=" + space.rawValue)), space: space)
    }

    public func saveSpaceItem(_ payload: [String: Any]) throws -> Bool {
        try object(call("POST", "/v1/spaces/items", payload))["saved"] as? Bool == true
    }

    public func openSpaceItem(_ space: ContextSpace, item: String) throws -> SpaceSavedWork {
        try SpaceSavedWork.decode(object(call("POST", "/v1/spaces/open", ["space": space.rawValue, "item_id": item])))
    }

    public func removeSpaceItem(_ space: ContextSpace, item: String) throws -> Bool {
        try object(call("POST", "/v1/spaces/remove", ["space": space.rawValue, "item_id": item]))["removed"] as? Bool == true
    }

    public func previewSpaceRecord(_ space: ContextSpace, reference: String, version: Int) throws -> SpaceRecordSnippet {
        let raw = try object(call("POST", "/v1/spaces/record", ["space": space.rawValue, "reference": reference, "version": version]))
        return try SpaceRecordSnippet.decode(raw, space: space, reference: reference, version: version)
    }

    public func githubWorkIssues() throws -> [String: Any] { try object(call("GET", "/v1/work/github-issues")) }
    public func connectedWorkProjects() throws -> [String: Any] { try object(call("GET", "/v1/work/projects")) }

    public func homeDevices() throws -> [String: Any] { try object(call("GET", "/v1/home/devices")) }

    public func homeEnergy(changeAt: Date? = nil) throws -> [String: Any] {
        let path = "/v1/home/energy"
        guard let changeAt else { return try object(call("GET", path)) }
        let seconds = changeAt.timeIntervalSince1970.rounded(.down)
        guard (0...9_999_999_999).contains(seconds) else { throw AtlasError.core(code: "invalid_request") }
        return try object(call("GET", path + "?change_at=\(Int(seconds))"))
    }

    public func newsBriefing() throws -> [String: Any] {
        try object(call("GET", "/v1/interests/news"))
    }

    public func newsFile(_ feed: String) throws -> [String: Any] {
        try object(call("POST", "/v1/interests/news-file", ["feed": feed]))
    }

    public func revealDocument(task: String, citation: Int, version: String) throws -> URL {
        let reply = try object(call("POST", "/v1/evidence/reveal-file",
                                    ["task_id": task, "citation_index": citation, "expected_version": version]))
        guard let path = reply["path"] as? String, path.hasPrefix("/"), path.utf8.count <= 4_096 else {
            throw AtlasError.core(code: "internal_error")
        }
        return URL(fileURLWithPath: path)
    }

    public func nativeLocalCalendars() throws -> LocalCalendarTargets {
        let raw = try object(call("GET", "/v1/calendar/local-targets"))
        guard let checked = LocalCalendarTargets.parse(raw) else { throw AtlasError.core(code: "internal_error") }
        return checked
    }

    public func addNativeCalendarBlock(calendar: String, grant: String, title: String, start: Date, end: Date, request: UUID) throws -> [String: Any] {
        let formatter = ISO8601DateFormatter()
        let payload = ["calendar": calendar, "grant": grant, "title": title,
                       "starts": formatter.string(from: start), "ends": formatter.string(from: end)]
        let key = "native-block-" + request.uuidString.lowercased()
        return try object(call("POST", "/v1/actions", ["action": "calendar.create_native_block", "payload": payload, "idempotency_key": key]))
    }

    public func calendarWindows(starts: Date, ends: Date, minutes: Int, appleCalendar: Bool) throws -> CalendarWindows {
        let iso = ISO8601DateFormatter()
        let raw = try object(call("POST", "/v1/calendar/windows/preview",
                                  ["starts": iso.string(from: starts), "ends": iso.string(from: ends),
                                   "minutes": minutes, "apple_calendar": appleCalendar]))
        return try JSONDecoder().decode(CalendarWindows.self, from: JSONSerialization.data(withJSONObject: raw))
    }

    public func sportsSchedule(_ document: Data) throws -> SportsSchedulePreview {
        let response = try object(callBytes("POST", "/v1/interests/sports-schedule/preview", document))
        return try JSONDecoder().decode(SportsSchedulePreview.self, from: JSONSerialization.data(withJSONObject: response))
    }

    public func cricketStats(_ question: String) throws -> [String: Any] {
        try object(call("POST", "/v1/interests/test-stats", ["question": question]))
    }

    public func publicResearchSettings() throws -> PublicResearchSettings {
        let response = try object(call("GET", "/v1/settings/public-research"))
        return try JSONDecoder().decode(PublicResearchSettings.self, from: JSONSerialization.data(withJSONObject: response))
    }

    public func setPublicResearchSettings(_ template: String?) throws -> PublicResearchSettings {
        let value: Any = template.map { $0 as Any } ?? NSNull()
        let response = try object(call("POST", "/v1/settings/public-research", ["template": value]))
        return try JSONDecoder().decode(PublicResearchSettings.self, from: JSONSerialization.data(withJSONObject: response))
    }

    public func appleAccountReview(hold: Bool? = nil) throws -> Bool {
        let route = "/v1/consent/account-review"
        let raw: [String: Any]
        if let hold { raw = try object(call("POST", route, ["hold": hold])) }
        else { raw = try object(call("GET", route)) }
        guard let pending = raw["pending"] as? Bool else { throw AtlasError.core(code: "internal_error") }
        return pending
    }

    public func importCricketArchive(path: String) throws -> [String: Any] {
        try object(call("POST", "/v1/interests/test-stats/import", ["path": path]))
    }

    public func cricketHistory(_ question: String) throws -> [String: Any] {
        try object(call("POST", "/v1/interests/cricket-history", ["question": question]))
    }

    /// What Atlas can do now, computed by the Core from its real parts (UC-032).
    public func capabilities() throws -> [String: Any] { try object(call("GET", "/v1/capabilities")) }

    /// What needs the owner's attention, computed by the Core from the owner's own records.
    public func attention() throws -> [[String: Any]] { (try object(call("GET", "/v1/attention")))["items"] as? [[String: Any]] ?? [] }

    public func homeAttention(zone: TimeZone, readAt: Date) throws -> HomeAttentionSnapshot {
        var query = URLComponents()
        query.queryItems = [URLQueryItem(name: "paperwork_zone", value: zone.identifier)]
        guard let suffix = query.percentEncodedQuery else { throw AtlasError.core(code: "invalid_request") }
        let reply = try object(call("GET", "/v1/attention?" + suffix))
        let rows = reply["items"] as? [[String: Any]] ?? []
        return HomeAttentionSnapshot(items: rows.compactMap { ActivityItem.fromAttention($0, now: readAt) },
                                     paperwork: PaperworkDeadlineCounts(reply["paperwork"]), more: reply["more"] as? Bool == true)
    }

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

    /// Grant one chosen paired phone read-only access to the existing task.
    public func shareTaskHandoff(_ taskID: String, device: String) throws -> [String: Any] {
        try object(call("POST", "/v1/handoffs/share", ["task_id": taskID, "device_id": device]))
    }
    public func revokeTaskHandoff(_ taskID: String) throws -> [String: Any] {
        try object(call("POST", "/v1/handoffs/revoke", ["task_id": taskID]))
    }
    public func phoneHandoffs() throws -> [String: Any] {
        try object(call("GET", "/v1/handoffs"))
    }
    public func readPhoneHandoff(_ taskID: String) throws -> [String: Any] {
        try object(call("POST", "/v1/handoffs/read", ["task_id": taskID]))
    }

    /// The owner's conversation history (owner client only): past questions, pinned first then newest first; `query` matches the question text, `scope` is active, archived or all.
    public func conversations(query: String, scope: String) throws -> [String: Any] { try object(call("POST", "/v1/conversations/search", ["query": query, "view": scope])) }
    /// Pin, unpin, archive, unarchive or delete one conversation. Delete removes it from the Core for good.
    public func changeConversation(_ taskID: String, change: String) throws -> [String: Any] { try object(call("POST", "/v1/conversations/change", ["task_id": taskID, "change": change])) }

    /// Paired devices (owner only), a pairing offer for a new device, and revocation.
    public func devices() throws -> [[String: Any]] {
        guard let rows = try object(call("GET", "/v1/devices"))["devices"] as? [[String: Any]] else {
            throw AtlasError.core(code: "internal_error")
        }
        return rows
    }
    public func openPairingOffer() throws -> [String: Any] { try object(call("POST", "/v1/devices/offer", [:])) }
    public func revokeDevice(_ deviceID: String) throws -> Bool { (try object(call("POST", "/v1/devices/revoke", ["device_id": deviceID])))["revoked"] as? Bool ?? false }
}
