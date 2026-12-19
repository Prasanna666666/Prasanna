import AtlasKit
import CryptoKit
import Foundation

/// A cache of Vision's suggested topic labels, not pixels, captions, locations or personal identities.
/// The owner must opt in on this Mac. A different grant cannot decrypt or reuse any previous entry.
actor PhotoArchiveTopicCache {
    static let shared = PhotoArchiveTopicCache()

    struct Ticket: Sendable { fileprivate let generation: UUID }

    private struct Active {
        let ticket: UUID
        let root: URL
        let key: SymmetricKey
    }

    private var active: Active?
    private static let freeReserve = 512 * 1_024 * 1_024
    private static let format = "atlas-photo-topics-1|" + ProcessInfo.processInfo.operatingSystemVersionString

    func begin(root: URL, grant: String) throws -> Ticket {
        guard LocalPhotoPreview.allowsTopicPersistence else { throw AtlasError.core(code: "source_denied") }
        let credentials = try KeyStore.photoArchiveKey(grant: grant)
        if credentials.replaced, FileManager.default.fileExists(atPath: root.path) {
            try FileManager.default.removeItem(at: root)
        }
        try ensureDirectory(root)
        var directory = root
        try directory.setResourceValues(URLResourceValues.backupExcluded)
        let id = UUID()
        active = Active(ticket: id, root: root, key: SymmetricKey(data: credentials.key))
        return Ticket(generation: id)
    }

    func labels(for id: String, stamp: String, ticket: Ticket) -> [String]? {
        guard let active, active.ticket == ticket.generation, LocalPhotoPreview.allowsTopicPersistence,
              let file = path(id, in: active.root),
              let values = try? file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
              values.isRegularFile == true, values.isSymbolicLink != true,
              let size = values.fileSize, (0...PhotoTopicCacheEnvelope.maximumBytes).contains(size),
              let data = try? Data(contentsOf: file), data.count == size else { return nil }
        return PhotoTopicCacheEnvelope.open(data, key: active.key, id: id, revision: Self.format + "|" + stamp)
    }

    func store(_ labels: [String], for id: String, stamp: String, ticket: Ticket) -> Bool {
        guard let active, active.ticket == ticket.generation, LocalPhotoPreview.allowsTopicPersistence,
              let file = path(id, in: active.root),
              let volume = try? active.root.resourceValues(forKeys: [.volumeAvailableCapacityKey]),
              let free = volume.volumeAvailableCapacity, free >= Self.freeReserve else { return false }
        do {
            try ensureDirectory(file.deletingLastPathComponent())
            guard let box = PhotoTopicCacheEnvelope.seal(labels, key: active.key, id: id, revision: Self.format + "|" + stamp) else { return false }
            try box.write(to: file, options: .atomic)
            return true
        } catch { return false }
    }

    func pruneOutside(_ seen: Set<String>, ticket: Ticket) -> Bool {
        guard let active, active.ticket == ticket.generation, LocalPhotoPreview.allowsTopicPersistence else { return false }
        do {
            for bucket in try FileManager.default.contentsOfDirectory(at: active.root, includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey]) {
                let properties = try bucket.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
                guard properties.isDirectory == true, properties.isSymbolicLink != true,
                      bucket.lastPathComponent.range(of: #"\A[0-9a-f]{2}\z"#, options: .regularExpression) != nil else { continue }
                for file in try FileManager.default.contentsOfDirectory(at: bucket, includingPropertiesForKeys: nil) where file.pathExtension == "sealed" {
                    try Task.checkCancellation()
                    if !seen.contains(file.deletingPathExtension().lastPathComponent) { try FileManager.default.removeItem(at: file) }
                }
            }
            return true
        } catch { return false }
    }

    func finish(_ ticket: Ticket) {
        if active?.ticket == ticket.generation { active = nil }
    }

    /// Retire the ticket first so an in-flight scan cannot recreate the old index.
    @discardableResult
    func purge(root: URL) -> Bool {
        active = nil
        let erasedKey = KeyStore.deletePhotoArchiveKey()
        do {
            if FileManager.default.fileExists(atPath: root.path) { try FileManager.default.removeItem(at: root) }
            return true
        } catch { return erasedKey }
    }

    private func path(_ id: String, in root: URL) -> URL? {
        guard id.range(of: #"\Ap[0-9a-f]{24}\z"#, options: .regularExpression) != nil else { return nil }
        return root.appendingPathComponent(String(id.dropFirst().prefix(2)), isDirectory: true)
            .appendingPathComponent(id).appendingPathExtension("sealed")
    }

    private func ensureDirectory(_ url: URL) throws {
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let attrs = try url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard attrs.isDirectory == true, attrs.isSymbolicLink != true else { throw AtlasError.core(code: "source_denied") }
    }
}

private extension URLResourceValues {
    static var backupExcluded: Self {
        var values = Self()
        values.isExcludedFromBackup = true
        return values
    }
}
