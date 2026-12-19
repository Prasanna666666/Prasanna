import CryptoKit
import Foundation
import XCTest
@testable import AtlasKit

final class AuthenticatedCoreRepliesTests: XCTestCase {
    private struct Fixture: HTTPTransport {
        let reply: UnixHTTP.Response
        func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
            XCTAssertEqual(headers["x-atlas-reply-proof"], "v1")
            return reply
        }
    }

    private let headers = ["x-atlas-client": "phone-fixture-1", "x-atlas-nonce": "fixture-nonce-1",
                           "x-atlas-signature": "fixture-device-signature", "x-atlas-api-version": "1.1"]
    private let path = "/v1/index/status"

    func testMissingOrChangedReplyIsNeverDeliveredToThePhone() throws {
        let core = Curve25519.Signing.PrivateKey()
        let key = core.publicKey.rawRepresentation
        let pin = SHA256.hash(data: key).map { String(format: "%02x", $0) }.joined()
        let body = Data("{\"ready\":true}".utf8)
        let proof = try core.signature(for: AuthenticatedCoreReplies.canonical(
            method: "GET", target: path, client: "phone-fixture-1", nonce: "fixture-nonce-1", request: Data(),
            status: 200, version: "1.1", response: body
        ))
        let response = ["x-atlas-api-version": "1.1", "x-atlas-reply-core-key": key.base64EncodedString(),
                        "x-atlas-reply-signature": proof.base64EncodedString()]
        let valid = AuthenticatedCoreReplies(upstream: Fixture(reply: .init(status: 200, headers: response, body: body)), fingerprint: pin)
        XCTAssertEqual(try valid.send(method: "GET", target: path, headers: headers, body: Data()).body, body)
        let statusChanged = AuthenticatedCoreReplies(upstream: Fixture(reply: .init(status: 403, headers: response, body: body)), fingerprint: pin)
        XCTAssertThrowsError(try statusChanged.send(method: "GET", target: path, headers: headers, body: Data()))
        let absent = AuthenticatedCoreReplies(upstream: Fixture(reply: .init(status: 200, headers: ["x-atlas-api-version": "1.1"], body: body)), fingerprint: pin)
        XCTAssertThrowsError(try absent.send(method: "GET", target: path, headers: headers, body: Data()))
        var newer = headers
        newer["x-atlas-nonce"] = "fixture-nonce-2"
        XCTAssertThrowsError(try valid.send(method: "GET", target: path, headers: newer, body: Data()))
    }
}
