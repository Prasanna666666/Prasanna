import CryptoKit
import XCTest
@testable import AtlasKit

final class SelectedMailAttachmentReviewTests: XCTestCase {
    let source = "m" + String(repeating: "a", count: 24)
    let digest = String(repeating: "b", count: 64)
    let ticket = String(repeating: "c", count: 32)

    private func choices(_ paths: [[Int]], name: String = "invoice.pdf", blocked: Int = 0) -> [String: Any] {
        ["ticket": ticket, "choices": paths.map { ["path": $0 as Any, "name": name] }, "blocked": blocked]
    }

    func testTargetOnlyComesFromAnExactCheckedMailCitation() {
        var evidence: [String: Any] = ["source_type": "mail", "source_id": source, "version_sha256": digest]
        XCTAssertEqual(SelectedMailAttachmentTarget(evidence: evidence, displayedVersion: digest, checked: true)?.sourceID, source)
        XCTAssertNil(SelectedMailAttachmentTarget(evidence: evidence, displayedVersion: digest, checked: false))
        XCTAssertNil(SelectedMailAttachmentTarget(evidence: evidence, displayedVersion: String(repeating: "a", count: 64), checked: true))
        evidence["source_type"] = "documents"
        XCTAssertNil(SelectedMailAttachmentTarget(evidence: evidence, displayedVersion: digest, checked: true))
    }

    func testSignedTransportOnlyPreviewsChoicesFromTheActiveTicket() throws {
        let transport = ScriptedTransport()
        let owner = DeviceIdentity.generate()
        let client = CoreClient(transport: transport, signer: owner.signer, clientID: owner.id)
        let endpoint = "/v1/mail/attachments/review"
        let list = try JSONSerialization.data(withJSONObject: choices([[1]]))
        transport.answers[endpoint] = (200, String(decoding: list, as: UTF8.self))
        let evidence: [String: Any] = ["source_type": "mail", "source_id": source, "version_sha256": digest]
        let target = try XCTUnwrap(SelectedMailAttachmentTarget(evidence: evidence, displayedVersion: digest, checked: true))
        let review = try client.beginSelectedMailAttachmentReview(sourceID: target.sourceID, expectedBody: target.messageVersion)
        XCTAssertEqual(review.choices.map(\.path), [[1]])
        let wrong = try XCTUnwrap(try SelectedMailAttachmentChoices.decode(choices([[2]])).choices.first)
        XCTAssertThrowsError(try client.previewSelectedMailAttachment(review, choice: wrong))
        let previewPath = "/v1/mail/attachments/preview"
        transport.answers[previewPath] = (200, #"{"status":"extracted","name":"invoice.pdf","text":"Local excerpt","truncated":false}"#)
        XCTAssertEqual(try client.previewSelectedMailAttachment(review, choice: review.choices[0]).text, "Local excerpt")
        transport.answers["/v1/mail/attachments/close"] = (200, #"{"closed":true}"#)
        XCTAssertNoThrow(try client.closeSelectedMailAttachmentReview(review))
    }

    func testSearchAcceptsOnlyTheExplicitCheckedPartsAndExactReturnedNames() throws {
        let transport = ScriptedTransport()
        let owner = DeviceIdentity.generate()
        let client = CoreClient(transport: transport, signer: owner.signer, clientID: owner.id)
        let review = try SelectedMailAttachmentChoices.decode(choices([[1], [2], [3]]))
        let selected = Array(review.choices.prefix(2))
        let endpoint = "/v1/mail/attachments/search-preview"
        let exact = #"{"parts":[{"path":[1],"name":"invoice.pdf","status":"extracted","matches":[{"line":2,"text":"Local invoice excerpt","clipped":false}],"limited":false}],"remaining":1}"#
        transport.answers[endpoint] = (200, exact)
        let result = try client.searchSelectedMailAttachmentPreviews(review, choices: selected, query: "invoice")
        XCTAssertEqual(result.remaining, 1)
        XCTAssertEqual(result.parts[0].matches[0].text, "Local invoice excerpt")
        XCTAssertThrowsError(try client.searchSelectedMailAttachmentPreviews(review, choices: [], query: "invoice"))
        let unselected = try XCTUnwrap(try SelectedMailAttachmentChoices.decode(choices([[7]])).choices.first)
        XCTAssertThrowsError(try client.searchSelectedMailAttachmentPreviews(review, choices: [unselected], query: "invoice"))
        transport.answers[endpoint] = (200, exact.replacingOccurrences(of: "[1]", with: "[3]"))
        XCTAssertThrowsError(try client.searchSelectedMailAttachmentPreviews(review, choices: selected, query: "invoice"))
        transport.answers[endpoint] = (200, exact.replacingOccurrences(of: "invoice.pdf", with: "another.pdf"))
        XCTAssertThrowsError(try client.searchSelectedMailAttachmentPreviews(review, choices: selected, query: "invoice"))
    }

    func testSearchAcceptsTheOptionalPDFPageAndRejectsInvalidPageNumbers() throws {
        let selection = try SelectedMailAttachmentChoices.decode(choices([[1]]))
        let part: [String: Any] = [
            "path": [1], "name": "invoice.pdf", "status": "extracted", "limited": false,
        ]
        for page in [3, 0, 2001] {
            let hits: [[String: Any]] = [["line": 7, "text": "Invoice", "clipped": false, "page": page]]
            let response: [String: Any] = ["parts": [part.merging(["matches": hits]) { _, new in new }], "remaining": 0]
            if page == 3 {
                let value = try SelectedMailAttachmentSearch.decode(response, choices: selection.choices)
                XCTAssertEqual(value.parts.first?.matches.first?.page, 3)
            } else {
                XCTAssertThrowsError(try SelectedMailAttachmentSearch.decode(response, choices: selection.choices))
            }
        }
    }

    func testScanBytesNeedAnExactTicketPartPageAndPayloadDigest() throws {
        let choice = try XCTUnwrap(try SelectedMailAttachmentChoices.decode(choices([[1]])).choices.first)
        let bytes = Data("synthetic signed scan".utf8)
        let digest = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
        let raw: [String: Any] = [
            "format": ".pdf", "page": 2, "ticket": ticket,
            "path": [1], "payload_digest": digest, "scan_bytes": bytes.base64EncodedString(),
        ]
        XCTAssertEqual(try SelectedMailAttachmentScanInput.decode(raw, choice: choice, ticket: ticket, page: 2).data, bytes)
        XCTAssertThrowsError(try SelectedMailAttachmentScanInput.decode(raw, choice: choice, ticket: ticket, page: 1))
        XCTAssertThrowsError(try SelectedMailAttachmentScanInput.decode(raw, choice: choice, ticket: String(repeating: "d", count: 32), page: 2))
        let wrongPart = raw.merging(["path": [2]]) { _, incoming in incoming }
        XCTAssertThrowsError(try SelectedMailAttachmentScanInput.decode(wrongPart, choice: choice, ticket: ticket, page: 2))
        let wrongDigest = raw.merging(["payload_digest": String(repeating: "c", count: 64)]) { _, incoming in incoming }
        XCTAssertThrowsError(try SelectedMailAttachmentScanInput.decode(wrongDigest, choice: choice, ticket: ticket, page: 2))
    }

    func testMailboxSearchRequiresExactTicketOffsetAndMIMEIdentityBeforeReopening() throws {
        let scope = try MailboxAttachmentScope.decode(["ticket": ticket, "indexed_messages": 6, "partial_index": false])
        let firstPart: [String: Any] = [
            "path": [1], "name": "statement.pdf", "status": "extracted", "limited": false,
            "matches": [["line": 2, "text": "Invoice 12.30", "clipped": false, "page": 2]],
        ]
        let entry: [String: Any] = [
            "source_id": source, "body_version": digest, "message_sha256": String(repeating: "d", count: 64),
            "subject": "Original message", "parts": [firstPart], "scans": [],
        ]
        let page: [String: Any] = ["ticket": ticket, "processed": 4, "incomplete": 1, "next_offset": 4, "messages": [entry]]
        let exact = try MailboxAttachmentPage.decode(page, scope: scope, offset: 0)
        XCTAssertEqual(exact.messages.first?.bodyVersion, digest)
        XCTAssertEqual(exact.messages.first?.parts.first?.matches.first?.page, 2)
        XCTAssertThrowsError(try MailboxAttachmentPage.decode(page, scope: scope, offset: 1))
        let invalid = entry.merging(["message_sha256": "wrong"]) { _, incoming in incoming }
        XCTAssertThrowsError(try MailboxAttachmentPage.decode(
            page.merging(["messages": [invalid]]) { _, incoming in incoming }, scope: scope, offset: 0
        ))
    }


    func testOneAttachmentAnswerNeverAcceptsAnotherSourceType() throws {
        let scope = try MailboxAttachmentScope.decode(["ticket": ticket, "indexed_messages": 1, "partial_index": false])
        let evidence: [String: Any] = ["source_type": "mail_attachment", "locator": ["kind": "page", "page": 2]]
        let answer: [String: Any] = ["answer": "Invoice total 470.50.", "verification": ["status": "verified"],
                                     "citations": [["evidence": evidence]]]
        let reply: [String: Any] = ["ticket": ticket, "answer": answer]
        let received = try MailboxAttachmentAnswer.decode(reply, scope: scope)
        XCTAssertEqual(received.text, "Invoice total 470.50.")
        XCTAssertEqual(received.pages, [2])
        XCTAssertTrue(received.verified)
        let foreign = evidence.merging(["source_type": "documents"]) { _, incoming in incoming }
        let otherAnswer = answer.merging(["citations": [["evidence": foreign]]]) { _, incoming in incoming }
        XCTAssertThrowsError(try MailboxAttachmentAnswer.decode(["ticket": ticket, "answer": otherAnswer], scope: scope))
        XCTAssertThrowsError(try MailboxAttachmentAnswer.decode(["ticket": "different", "answer": answer], scope: scope))
    }

}
