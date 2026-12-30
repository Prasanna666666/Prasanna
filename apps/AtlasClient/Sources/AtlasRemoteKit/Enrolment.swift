import CryptoKit
import Foundation
import Security

public enum ClientRole: String, Codable, Sendable { case owner, member }

/// What this client keeps after it is enrolled. `member` devices reach the Core remotely and verify every reply against the pinned fingerprint;
/// the `owner` client is the Mac that hosts the Core and uses its owner-only Unix socket.
public struct Enrolment: Codable, Equatable, Sendable {
    public let clientID: String
    public let keyBytes: Data
    public let role: ClientRole
    public let socketPath: String?
    public let address: String?
    public let fingerprint: String?
    public let certificate: String?

    public init(clientID: String, keyBytes: Data, role: ClientRole, socketPath: String? = nil, address: String? = nil, fingerprint: String? = nil, certificate: String? = nil) {
        self.certificate = certificate
        self.clientID = clientID; self.keyBytes = keyBytes; self.role = role
        self.socketPath = socketPath; self.address = address; self.fingerprint = fingerprint
    }

    public func client() -> CoreClient? {
        guard let signer = try? Curve25519.Signing.PrivateKey(rawRepresentation: keyBytes) else { return nil }
        if role == .owner, let socketPath { return CoreClient(transport: UnixHTTP(path: socketPath), signer: signer, clientID: clientID) }
        guard let address, let fingerprint, let remote = RemoteHTTP(address: address, certificate: certificate) else { return nil }
        return CoreClient(transport: AuthenticatedCoreReplies(upstream: remote, fingerprint: fingerprint), signer: signer, clientID: clientID)
    }
}

/// The enrolment in the Keychain: this device only, never backed up or synchronised.
public struct KeychainEnrolmentStore {
    private let service: String
    public init(service: String = "invalid.atlas.client.enrolment") { self.service = service }
    private var query: [String: Any] { [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service] }

    public func load() -> Enrolment? {
        var request = query
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var found: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &found) == errSecSuccess, let data = found as? Data else { return nil }
        return try? JSONDecoder().decode(Enrolment.self, from: data)
    }

    public func save(_ enrolment: Enrolment) throws {
        let encoded = try JSONEncoder().encode(enrolment)
        let attributes: [String: Any] = [
            kSecValueData as String: encoded,
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        ]
        // Replace the existing item in place. Deleting first would destroy a valid
        // pairing if the subsequent add failed (for example, while Keychain is locked).
        let status = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if status == errSecSuccess { return }
        guard status == errSecItemNotFound else { throw AtlasError.local("keychain") }

        var add = query
        add[kSecValueData as String] = encoded
        add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(add as CFDictionary, nil) == errSecSuccess else { throw AtlasError.local("keychain") }
    }

    @discardableResult
    public func erase() -> Bool {
        let status = SecItemDelete(query as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}

public enum DevicePairing {
    /// Pair over the address in the invite. Nothing is kept unless the Core proves it holds the key the invite pinned.
    public static func pair(inviteText: String, label: String) throws -> Enrolment {
        guard let invite = PairingInvite.parse(inviteText), let remote = RemoteHTTP(address: invite.address, certificate: invite.certificate) else { throw AtlasError.local("invite") }
        let identity = DeviceIdentity.generate()
        let nonce = PairingExchange.nonce()
        let client = CoreClient(transport: remote, signer: identity.signer, clientID: identity.id)
        let response = try client.pairDevice(PairingExchange.request(invite: invite, label: label, identity: identity, nonce: nonce))
        guard PairingExchange.verifyCore(invite: invite, identity: identity, nonce: nonce, response: response) else { throw AtlasError.local("reply_unverified") }
        return Enrolment(clientID: identity.id, keyBytes: identity.signer.rawRepresentation, role: .member,
                         address: invite.address, fingerprint: invite.fingerprint, certificate: invite.certificate)
    }
}
