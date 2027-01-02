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

/// The enrolment kept in an owner-only file in the Atlas data folder (NA-75). Not a Keychain item, so launch never prompts for a password.
/// The folder is 0700 and the file is 0600, so only this user can read the key.
struct OwnerKeyFile {
    enum WriteError: Error { case unwritable }
    static let folder = URL(fileURLWithPath: NSHomeDirectory() + "/Library/Application Support/Atlas", isDirectory: true)
    let url: URL

    init(name: String) { url = Self.folder.appendingPathComponent(name) }

    func load() -> Enrolment? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(Enrolment.self, from: data)
    }

    /// Replaces any earlier file in one step: the new key is written beside it with 0600 permissions from the start, then renamed over it,
    /// so there is never a moment without a key and the key is never readable by others.
    func save(_ enrolment: Enrolment) throws {
        try FileManager.default.createDirectory(at: Self.folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let data = try JSONEncoder().encode(enrolment)
        let fresh = Self.folder.appendingPathComponent("." + url.lastPathComponent + "." + UUID().uuidString)
        guard FileManager.default.createFile(atPath: fresh.path, contents: data, attributes: [.posixPermissions: 0o600]) else {
            throw WriteError.unwritable
        }
        guard rename(fresh.path, url.path) == 0 else {
            try? FileManager.default.removeItem(at: fresh)
            throw WriteError.unwritable
        }
    }

    @discardableResult
    func erase() -> Bool {
        if !FileManager.default.fileExists(atPath: url.path) { return true }
        return (try? FileManager.default.removeItem(at: url)) != nil
    }
}

/// Keys for this Mac app. The Core's first owner is enrolled from the values shown here by `apps/host/first_owner.py`, once.
enum OwnerEnrolment {
    /// The socket `apps/host/run_core.py` and `first_owner.py` use for the data folder `~/Library/Application Support/Atlas/Core`.
    static let socketPath = NSHomeDirectory() + "/Library/Application Support/Atlas/Core/core.sock"
    static let enrolled = OwnerKeyFile(name: "native-owner-enrolment.json")
    static let candidate = OwnerKeyFile(name: "native-owner-candidate.json")

    /// The owner that the set-up already enrolled on this Mac (core/tools/atlas_core_setup.py): the Core has one owner, so the app and the website use
    /// the same key. Only a private file of this user counts, and only after the set-up recorded that the Core accepted it.
    static func fromSetup() -> Enrolment? {
        let folder = OwnerKeyFile.folder.appendingPathComponent("Core")
        let key = folder.appendingPathComponent("website.key")
        guard FileManager.default.fileExists(atPath: folder.appendingPathComponent("website.enrolled").path),
              let facts = try? FileManager.default.attributesOfItem(atPath: key.path),
              facts[.type] as? FileAttributeType == .typeRegular,
              let mode = (facts[.posixPermissions] as? NSNumber)?.intValue, mode & 0o077 == 0,
              let seed = try? Data(contentsOf: key), seed.count == 32 else { return nil }
        return Enrolment(clientID: "atlas-website", keyBytes: seed, role: .owner)
    }

    /// The key is kept in the Atlas folder before it is shown, so quitting between enrolment and Connect does not lose it.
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
