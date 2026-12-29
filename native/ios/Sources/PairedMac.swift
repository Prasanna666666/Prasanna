import CryptoKit
import Foundation
import AtlasMacClient
import AtlasRemoteKit

/// Signed requests to the paired Mac Core over the verified remote channel: the address pinned in the pairing invite
/// (Tailscale or another private network). Signing, the pinned-fingerprint reply check and the HTTP transport are the
/// shared AtlasRemoteKit code. This type only carries them to the shared NativeCoreClient, as the Mac app does.
struct PairedCoreConnection: SignedAtlasCoreConnection {
    let address: String
    let fingerprint: String
    let certificate: String?
    let signer: Curve25519.Signing.PrivateKey
    let clientID: String

    func request(method: String, path: String, body: Data?) async throws -> SignedCoreReply {
        let payload = body ?? Data()
        var headers = try Signing.headers(signer: signer, clientID: clientID, version: "1.1", method: method, target: path, body: payload)
        headers["content-type"] = "application/json"
        guard let remote = RemoteHTTP(address: address, certificate: certificate) else { throw NativeCoreError.unavailable }
        let transport = AuthenticatedCoreReplies(upstream: remote, fingerprint: fingerprint)
        let signed = headers
        let reply = try await Task.detached(priority: .userInitiated) {
            try transport.send(method: method, target: path, headers: signed, body: payload)
        }.value
        return SignedCoreReply(status: reply.status, apiVersion: reply.headers["x-atlas-api-version"], body: reply.body)
    }
}

/// The pairing kept on this iPhone (NA-62): one Keychain item, this device only, never backed up or synchronised.
func isTailscaleAddress(_ address: String) -> Bool {
    guard let c = URLComponents(string: address), let scheme = c.scheme?.lowercased(), ["https", "http"].contains(scheme), let host = c.host?.lowercased(), !host.isEmpty, c.user == nil, c.password == nil, c.query == nil, c.fragment == nil else { return false }
    if host.hasSuffix(".ts.net") { return true }
    // Tailscale stable ULA prefix: fd7a:115c:a1e0::/48.
    if host.hasPrefix("fd7a:115c:a1e0:") { return true }
    let parts = host.split(separator: ".", omittingEmptySubsequences: false)
    guard parts.count == 4 else { return false }
    let octets = parts.compactMap { UInt8($0) }
    return octets.count == 4 && octets[0] == 100 && (64...127).contains(octets[1])
}

enum PairedMac {
    /// The phone is an ordinary member client. The ceiling is the same as the Mac-side paired role; the Core still checks every request.
    static let sourceCeiling: Set<String> = ["documents", "mail"]
    private static let store = KeychainEnrolmentStore(service: "com.atlas.local.mobile.pairing")

    /// The session for the pairing kept on this phone, if any. Read once at launch; nothing is shown before it is verified.
    static func restore() -> MobileSession? {
        store.load().flatMap { session(from: $0) }
    }

    static func session(from enrolment: Enrolment) -> MobileSession? {
        guard enrolment.role == .member, let address = enrolment.address, isTailscaleAddress(address), let fingerprint = enrolment.fingerprint,
              let signer = try? Curve25519.Signing.PrivateKey(rawRepresentation: enrolment.keyBytes) else { return nil }
        let connection = PairedCoreConnection(address: address, fingerprint: fingerprint, certificate: enrolment.certificate,
                                              signer: signer, clientID: enrolment.clientID)
        return MobileSession(verifiedConnection: connection, allowedSources: sourceCeiling)
    }

    static func save(_ enrolment: Enrolment) throws { try store.save(enrolment) }

    static func forget() { store.erase() }
}
