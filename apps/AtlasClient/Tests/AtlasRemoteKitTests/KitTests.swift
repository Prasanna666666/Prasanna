import CryptoKit
import XCTest
@testable import AtlasRemoteKit

/// Known-answer vectors from core/docs/CONTRACT_1_1.md (inputs: method post, target /v1/tasks?after=0, timestamp 1700000000, nonce abcdefgh12345678, body {"a":1}).
final class SigningTests: XCTestCase {
    let body = Data(#"{"a":1}"#.utf8)
    func hex(_ d: Data) -> String { d.map { String(format: "%02x", $0) }.joined() }

    func testVersion10MessageMatchesTheSpecificationVector() {
        let m = Signing.message(version: "1.0", method: "post", target: "/v1/tasks?after=0", timestamp: "1700000000", nonce: "abcdefgh12345678", body: body)
        XCTAssertEqual(hex(m), "504f53540a2f76312f7461736b733f61667465723d300a313730303030303030300a616263646566676831323334353637380a30313561626437663563633537613264643934623735393066303461643830383432373339303565653333656335636562656165363232373661393766383632")
    }

    func testVersion11MessageMatchesTheSpecificationVector() {
        let m = Signing.message(version: "1.1", method: "post", target: "/v1/tasks?after=0", timestamp: "1700000000", nonce: "abcdefgh12345678", body: body)
        XCTAssertEqual(hex(m), "312e310a504f53540a2f76312f7461736b733f61667465723d300a313730303030303030300a616263646566676831323334353637380a30313561626437663563633537613264643934623735393066303461643830383432373339303565653333656335636562656165363232373661393766383632")
    }

    func testTheSignatureVerifiesUnderThePublicKeyAndTheHeaderIsSentOnlyFor11() throws {
        let signer = Curve25519.Signing.PrivateKey()
        let h = try Signing.headers(signer: signer, clientID: "owner-mac-0001", version: "1.1", method: "GET", target: "/v1/consent", body: Data())
        let signature = Data(base64Encoded: h["x-atlas-signature"]!)!
        let message = Signing.message(version: "1.1", method: "GET", target: "/v1/consent", timestamp: h["x-atlas-timestamp"]!, nonce: h["x-atlas-nonce"]!, body: Data())
        XCTAssertTrue(signer.publicKey.isValidSignature(signature, for: message))
        XCTAssertEqual(h["x-atlas-api-version"], "1.1")
        XCTAssertNil(try Signing.headers(signer: signer, clientID: "c", version: "1.0", method: "GET", target: "/v1/version", body: Data())["x-atlas-api-version"])
    }

    func testOnlyPrivateAddressesMayUsePlainHTTP() {
        XCTAssertNotNil(RemoteHTTP(address: "http://100.64.0.1:8765"))
        XCTAssertNil(RemoteHTTP(address: "http://8.8.8.8:8765"))
        XCTAssertNil(RemoteHTTP(address: "http://example.com"))
        XCTAssertNotNil(RemoteHTTP(address: "https://example.com"))
    }

    func testMobilePairingAcceptsOnlyTailscaleEndpoints() {
        let fingerprint = String(repeating: "a", count: 64)
        let magicDNS = PairingInvite(code: "abcdefgh", fingerprint: fingerprint, address: "https://atlas.tailnet.ts.net")
        let tailnetIP = PairingInvite(code: "abcdefgh", fingerprint: fingerprint, address: "http://100.90.1.2:8765")
        let lan = PairingInvite(code: "abcdefgh", fingerprint: fingerprint, address: "http://192.168.1.2:8765")
        let publicHost = PairingInvite(code: "abcdefgh", fingerprint: fingerprint, address: "https://example.com")
        XCTAssertNotNil(PairingInvite.parse(magicDNS.text))
        XCTAssertNotNil(PairingInvite.parse(tailnetIP.text))
        XCTAssertNil(PairingInvite.parse(lan.text))
        XCTAssertNil(PairingInvite.parse(publicHost.text))
        XCTAssertFalse(PairingInvite.isTailscaleAddress("https://evilts.net"))
    }

    func testKeychainEnrolmentReplacementKeepsExactlyTheLatestVerifiedPairing() throws {
        let store = KeychainEnrolmentStore(service: "com.atlas.tests.pairing.\\(UUID().uuidString)")
        defer { XCTAssertTrue(store.erase()) }
        let first = Enrolment(clientID: "first", keyBytes: Data([1]), role: .member,
                              address: "https://first.tailnet.ts.net", fingerprint: String(repeating: "a", count: 64))
        let second = Enrolment(clientID: "second", keyBytes: Data([2]), role: .member,
                               address: "https://second.tailnet.ts.net", fingerprint: String(repeating: "b", count: 64))

        try store.save(first)
        XCTAssertEqual(store.load(), first)
        try store.save(second)
        XCTAssertEqual(store.load(), second)
        XCTAssertTrue(store.erase())
        XCTAssertNil(store.load())
    }

    func testAResentQuestionKeepsItsKeyAndAnApprovalGivesOneKey() throws {
        let body = try CoreClient.questionBody("q", scope: ["documents"])
        var state = ClientState()
        state.pendingQuestion = body
        XCTAssertEqual(try JSONDecoder().decode(ClientState.self, from: JSONEncoder().encode(state)).pendingQuestion, body)
        let action = ApprovedAction(approvalID: "0123456789abcdef", action: "notes.erase", payload: Data())
        XCTAssertEqual(action.idempotencyKey, ApprovedAction(approvalID: "0123456789abcdef", action: "notes.erase", payload: Data()).idempotencyKey)
        XCTAssertEqual(action.idempotencyKey.count, 64)
    }
}
