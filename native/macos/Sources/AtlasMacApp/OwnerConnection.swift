import AtlasMacClient
import AtlasRemoteKit
import CryptoKit
import Foundation

/// The owner connection this Mac app uses: the Core's owner-only Unix socket on this Mac, every request signed with the enrolled owner key.
/// Signing and the socket transport are the reviewed AtlasRemoteKit code (apps/AtlasClient). This type only carries them to the shared client.
struct OwnerSocketConnection: SignedOwnerCoreConnection {
    let socketPath: String
    let signer: Curve25519.Signing.PrivateKey
    let clientID: String

    func request(method: String, path: String, body: Data?) async throws -> SignedCoreReply {
        let payload = body ?? Data()
        var headers = try Signing.headers(signer: signer, clientID: clientID, version: "1.1", method: method, target: path, body: payload)
        headers["content-type"] = "application/json"
        let signed = headers
        let transport = UnixHTTP(path: socketPath)
        let reply = try await Task.detached(priority: .userInitiated) {
            try transport.send(method: method, target: path, headers: signed, body: payload)
        }.value
        return SignedCoreReply(status: reply.status, apiVersion: reply.headers["x-atlas-api-version"], body: reply.body)
    }
}

/// Keys for this Mac app. The Core's first owner is enrolled from the values shown here by `apps/host/first_owner.py`, once.
enum OwnerEnrolment {
    /// The socket `apps/host/run_core.py` and `first_owner.py` use for the data folder `~/Library/Application Support/Atlas/Core`.
    static let socketPath = NSHomeDirectory() + "/Library/Application Support/Atlas/Core/core.sock"
    static let enrolled = KeychainEnrolmentStore(service: "invalid.atlas.native.owner")
    static let candidate = KeychainEnrolmentStore(service: "invalid.atlas.native.owner-candidate")

    /// The key is kept in the Keychain before it is shown, so quitting between enrolment and Connect does not lose it.
    static func candidateKey() -> Enrolment? {
        if let kept = candidate.load() { return kept }
        let id = "owner-native-" + String(UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased().prefix(16))
        let fresh = Enrolment(clientID: id, keyBytes: Curve25519.Signing.PrivateKey().rawRepresentation, role: .owner)
        do { try candidate.save(fresh) } catch { return nil }
        return fresh
    }

    /// Remembers that `first_owner.py` exited 0 for this client, so a retry after a refused Core check does not re-run it (the Core would refuse a second owner).
    static let enrolmentDoneKey = "atlas.native.owner.enrolmentDoneFor"
    static var enrolmentDoneFor: String? { UserDefaults.standard.string(forKey: enrolmentDoneKey) }
    static func markEnrolmentDone(clientID: String) { UserDefaults.standard.set(clientID, forKey: enrolmentDoneKey) }
    static func clearEnrolmentDone() { UserDefaults.standard.removeObject(forKey: enrolmentDoneKey) }

    static func connection(for enrolment: Enrolment) -> OwnerSocketConnection? {
        guard enrolment.role == .owner, let signer = try? Curve25519.Signing.PrivateKey(rawRepresentation: enrolment.keyBytes) else { return nil }
        return OwnerSocketConnection(socketPath: socketPath, signer: signer, clientID: enrolment.clientID)
    }
}
