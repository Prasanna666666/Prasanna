import AtlasKit
import Darwin
import Foundation
import Security

/// The phone's pairing, kept in the Keychain: the device key never leaves this phone and is only usable while it is unlocked.
final class KeychainVault: DeviceVault {
    private let service = "invalid.atlas.phone.pairing"
    private let block = FileBlob(name: "pairing-blocked", denialMarker: true)
    private var blockedInProcess = false

    private struct Stored: Codable { let id: String; let keyBytes: Data; let fingerprint: String; let address: String }

    private var query: [String: Any] { [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service] }

    var requiresCleanupBeforePairing: Bool { blockedInProcess || !block.confirmedAbsent() }

    func load() -> PairedDevice? {
        guard !requiresCleanupBeforePairing else { return nil }
        var request = query
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var found: CFTypeRef?
        guard SecItemCopyMatching(request as CFDictionary, &found) == errSecSuccess, let data = found as? Data, let stored = try? JSONDecoder().decode(Stored.self, from: data) else { return nil }
        return PairedDevice(id: stored.id, keyBytes: stored.keyBytes, fingerprint: stored.fingerprint, address: stored.address)
    }

    func save(_ device: PairedDevice) throws {
        guard erase() else { throw AtlasError.local("keychain") }
        let data = try JSONEncoder().encode(Stored(id: device.id, keyBytes: device.keyBytes, fingerprint: device.fingerprint, address: device.address))
        var add = query
        add[kSecValueData as String] = data
        add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly  // never backed up, never moved to another phone
        guard SecItemAdd(add as CFDictionary, nil) == errSecSuccess else { throw AtlasError.local("keychain") }
        block.erase()
        guard block.confirmedAbsent() else {
            erase()
            throw AtlasError.local("keychain")
        }
        blockedInProcess = false
    }

    @discardableResult
    func erase() -> Bool {
        blockedInProcess = true
        _ = block.save(Data([1]))  // block stale pairing reads after a failed deletion when the marker can be stored
        let status = SecItemDelete(query as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }
}

/// A small file for the offline queue and the read cache, protected while the phone is locked and excluded from backups.
final class FileBlob: BlobStore {
    private let url: URL
    private let folder: URL
    private let denialMarker: Bool
    private static let maxBytes = 24 * 1024 * 1024

    init(name: String, denialMarker: Bool = false) {
        self.denialMarker = denialMarker
        let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Atlas", isDirectory: true)
        self.folder = folder
        url = folder.appendingPathComponent(name + ".json")
    }

    func confirmedAbsent() -> Bool {
        var info = stat()
        let found = url.path.withCString { Darwin.lstat($0, &info) }
        return found == -1 && errno == ENOENT
    }

    func load() -> Data? {
        let handleID = url.path.withCString { Darwin.open($0, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC) }
        guard handleID >= 0 else { return nil }
        let handle = FileHandle(fileDescriptor: handleID, closeOnDealloc: true)
        defer { try? handle.close() }
        var before = stat(), after = stat()
        guard fstat(handleID, &before) == 0, (before.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG),
              before.st_size >= 0, before.st_size <= off_t(Self.maxBytes) else { return nil }
        do {
            var bytes = Data()
            while let block = try handle.read(upToCount: 65_536), !block.isEmpty {
                guard bytes.count + block.count <= Self.maxBytes else { return nil }
                bytes.append(block)
            }
            guard fstat(handleID, &after) == 0, after.st_size == before.st_size, bytes.count == Int(before.st_size),
                  after.st_mtimespec.tv_sec == before.st_mtimespec.tv_sec,
                  after.st_mtimespec.tv_nsec == before.st_mtimespec.tv_nsec else { return nil }
            return bytes
        } catch { return nil }
    }

    @discardableResult
    func save(_ data: Data) -> Bool {
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            var directory = folder
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try directory.setResourceValues(values)
            guard try folder.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup == true else { return false }
            guard data.count <= Self.maxBytes, !denialMarker || data == Data([1]) else { return false }
            let privacy: Data.WritingOptions = denialMarker ? .completeFileProtectionUntilFirstUserAuthentication : .completeFileProtection
            try data.write(to: url, options: [.atomic, privacy])
            return true
        } catch { return false }
    }

    func erase() { try? FileManager.default.removeItem(at: url) }
}
