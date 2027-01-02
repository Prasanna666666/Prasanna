import CryptoKit
import Foundation

/// Pairing a device with the home Core (reused from the removed Mac app). The Mac shows an invite; the phone pins the Core's key fingerprint from it, proves it holds the one-time code, and checks that the Core proves its own identity
/// in return, so an impostor in the middle is refused. The phone then holds its own key (in the Keychain) and is an ordinary member client, never an owner.
public struct PairingInvite: Equatable {
    public let code: String
    public let fingerprint: String
    public let address: String
    /// SHA-256 of the relay's own certificate; present when Atlas made the certificate, and then the only one this device accepts.
    public let certificate: String?

    public init(code: String, fingerprint: String, address: String, certificate: String? = nil) {
        self.code = code; self.fingerprint = fingerprint; self.address = address; self.certificate = certificate
    }

    /// The invite the Mac shows: the Core's offer (a single-use code that lives five minutes and the Core's key fingerprint) plus the address the owner's phone will reach the Mac at.
    public static func make(offer: [String: Any], address: String) -> PairingInvite? {
        guard let code = offer["code"] as? String, let fingerprint = offer["core_fingerprint"] as? String else { return nil }
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        let invite = PairingInvite(code: code, fingerprint: fingerprint, address: trimmed, certificate: offer["tls_certificate_sha256"] as? String)
        return PairingInvite.parse(invite.text) == nil ? nil : invite  // only an invite a phone would accept is shown
    }

    /// Mobile pairing accepts only Tailscale MagicDNS or tailnet IP addresses.
    public static func isTailscaleAddress(_ address: String) -> Bool {
        guard let c = URLComponents(string: address), let scheme = c.scheme?.lowercased(), ["https", "http"].contains(scheme), let host = c.host?.lowercased(), !host.isEmpty, c.user == nil, c.password == nil, c.query == nil, c.fragment == nil else { return false }
        if host.hasSuffix(".ts.net") || host.hasPrefix("fd7a:115c:a1e0:") { return true }
        let parts = host.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return false }
        let octets = parts.compactMap { UInt8($0) }
        return octets.count == 4 && octets[0] == 100 && (64...127).contains(octets[1])
    }

    /// `atlas://pair?code=…&fp=…&addr=…`: what the Mac shows (as text or a QR code) and the phone reads. Anything malformed is not an invite.
    public static func parse(_ text: String) -> PairingInvite? {
        guard let components = URLComponents(string: text.trimmingCharacters(in: .whitespacesAndNewlines)), components.scheme == "atlas", components.host == "pair" else { return nil }
        let pairs = (components.queryItems ?? []).compactMap { item in item.value.map { (item.name, $0) } }
        guard Set(pairs.map { $0.0 }).count == pairs.count else { return nil }  // a repeated parameter is not an invite (and must never trap)
        let items = Dictionary(uniqueKeysWithValues: pairs)
        guard let code = items["code"], let fp = items["fp"], let addr = items["addr"] else { return nil }
        let codeOK = code.range(of: "^[A-Za-z0-9_-]{8,64}$", options: .regularExpression) != nil
        let fpOK = fp.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil
        let tls = items["tls"]
        let tlsOK = tls.map { $0.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil && addr.lowercased().hasPrefix("https://") } ?? true
        guard codeOK, fpOK, tlsOK, isTailscaleAddress(addr), RemoteHTTP(address: addr) != nil else { return nil }
        return PairingInvite(code: code, fingerprint: fp, address: addr, certificate: tls)
    }

    public var text: String {
        var components = URLComponents()
        components.scheme = "atlas"
        components.host = "pair"
        components.queryItems = [URLQueryItem(name: "code", value: code), URLQueryItem(name: "fp", value: fingerprint), URLQueryItem(name: "addr", value: address)]
        if let certificate { components.queryItems?.append(URLQueryItem(name: "tls", value: certificate)) }
        return components.string ?? ""
    }
}

public struct DeviceIdentity {
    public let id: String
    public let signer: Curve25519.Signing.PrivateKey

    public init(id: String, signer: Curve25519.Signing.PrivateKey) { self.id = id; self.signer = signer }

    public static func generate() -> DeviceIdentity {
        DeviceIdentity(id: "device-" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased().prefix(24), signer: Curve25519.Signing.PrivateKey())
    }
}

public enum PairingExchange {
    public static func nonce() -> String { UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased() }

    public static func request(invite: PairingInvite, label: String, identity: DeviceIdentity, nonce: String) -> [String: Any] {
        ["code": invite.code, "device_id": identity.id, "label": String(label.prefix(60)), "public_key": identity.signer.publicKey.rawRepresentation.base64EncodedString(), "nonce": nonce]
    }

    /// The device's check of the Core: the key it presented must hash to the fingerprint pinned from the invite, and must have signed THIS device's key and nonce.
    public static func verifyCore(invite: PairingInvite, identity: DeviceIdentity, nonce: String, response: [String: Any]) -> Bool {
        guard let keyText = response["core_public_key"] as? String, let proofText = response["proof"] as? String,
              let keyData = Data(base64Encoded: keyText), let proof = Data(base64Encoded: proofText),
              let coreKey = try? Curve25519.Signing.PublicKey(rawRepresentation: keyData) else { return false }
        let fingerprint = SHA256.hash(data: keyData).map { String(format: "%02x", $0) }.joined()
        guard fingerprint == invite.fingerprint else { return false }
        return coreKey.isValidSignature(proof, for: identity.signer.publicKey.rawRepresentation + Data(nonce.utf8))
    }
}

