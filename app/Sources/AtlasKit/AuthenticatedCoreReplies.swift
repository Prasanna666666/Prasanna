import CryptoKit
import Foundation

/// Makes the Mac authenticate every complete JSON reply against the fingerprint pinned at pairing.
/// This is integrity and origin authentication, not an encryption layer; keep the channel protected.
public struct AuthenticatedCoreReplies: HTTPTransport {
    private let upstream: any HTTPTransport
    private let fingerprint: String

    public init(upstream: any HTTPTransport, fingerprint: String) {
        self.upstream = upstream
        self.fingerprint = fingerprint
    }

    private static let proof = "x-atlas-reply-proof"
    private static let key = "x-atlas-reply-core-key"
    private static let signature = "x-atlas-reply-signature"
    private static let api = "x-atlas-api-version"
    private static let invalid = AtlasError.local("Atlas couldn’t verify the reply from your paired Mac.")

    private static func digest(_ value: Data) -> String {
        SHA256.hash(data: value).map { String(format: "%02x", $0) }.joined()
    }

    static func canonical(method: String, target: String, client: String, nonce: String,
                          request: Data, status: Int, version: String, response: Data) -> Data {
        Data(["atlas-core-reply/v1", method, target, client, nonce, digest(request), String(status), version, digest(response)]
            .joined(separator: "\n").utf8)
    }

    private static func lowered(_ fields: [String: String]) -> [String: String]? {
        var normalized: [String: String] = [:]
        for (name, value) in fields {
            guard normalized.updateValue(value, forKey: name.lowercased()) == nil else { return nil }
        }
        return normalized
    }

    public func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
        guard var request = Self.lowered(headers), request[Self.proof] == nil,
              let nonce = request["x-atlas-nonce"], let client = request["x-atlas-client"],
              request[Self.api] == "1.1", request["x-atlas-signature"] != nil else { throw Self.invalid }
        request[Self.proof] = "v1"
        let response = try upstream.send(method: method, target: target, headers: request, body: body)
        guard let fields = Self.lowered(response.headers), fields[Self.api] == "1.1",
              let key = fields[Self.key].flatMap({ Data(base64Encoded: $0) }), Self.digest(key) == fingerprint,
              let signature = fields[Self.signature].flatMap({ Data(base64Encoded: $0) }),
              let verifier = try? Curve25519.Signing.PublicKey(rawRepresentation: key),
              verifier.isValidSignature(signature, for: Self.canonical(method: method, target: target, client: client, nonce: nonce,
                   request: body, status: response.status, version: "1.1", response: response.body)) else { throw Self.invalid }
        return response
    }
}
