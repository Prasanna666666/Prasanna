import Darwin
import Foundation

/// One owner-initiated read of macOS's existing metadata. This code never enumerates a folder,
/// asks Spotlight to reindex it, or treats metadata as document evidence.
@MainActor
enum SpotlightFileLookup {
    static let maximum = 20
    private static let maximumPolls = 30
    private static let plainExtensions: Set<String> = ["txt", "md", "log", "csv", "tsv"]

    struct Outcome {
        let files: [URL]
        let reachedLimit: Bool
    }

    struct RootIdentity: Equatable, Sendable {
        let path: String
        let device: Int64
        let inode: UInt64

        nonisolated static func read(_ folder: URL) -> RootIdentity? {
            guard folder.isFileURL else { return nil }
            let root = folder.standardizedFileURL.resolvingSymlinksInPath()
            guard let values = try? root.resourceValues(forKeys: [.isDirectoryKey, .volumeIsLocalKey, .isUbiquitousItemKey]),
                  values.isDirectory == true, values.volumeIsLocal == true, values.isUbiquitousItem != true else { return nil }
            var info = stat()
            guard root.path.withCString({ lstat($0, &info) }) == 0,
                  (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFDIR) else { return nil }
            return RootIdentity(path: root.path, device: Int64(info.st_dev), inode: UInt64(info.st_ino))
        }

        nonisolated func matches(_ folder: URL) -> Bool { Self.read(folder) == self }
    }

    static func pin(_ folder: URL) -> RootIdentity? {
        let granted = folder.startAccessingSecurityScopedResource()
        defer { if granted { folder.stopAccessingSecurityScopedResource() } }
        return RootIdentity.read(folder)
    }

    /// Disambiguate identically named documents using only their already-selected folder scope.
    static func displayName(_ file: URL, under root: RootIdentity, in files: [URL]) -> String {
        let name = file.lastPathComponent
        guard files.filter({ $0.lastPathComponent == name }).count > 1 else { return name }
        let prefix = URL(fileURLWithPath: root.path, isDirectory: true).pathComponents
        let actual = file.standardizedFileURL.pathComponents
        guard actual.count > prefix.count, actual.starts(with: prefix) else { return name }
        return actual.dropFirst(prefix.count).joined(separator: "/")
    }

    static func allowedQuery(_ text: String) -> String? {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (2...100).contains(value.utf8.count),
              value.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }) else { return nil }
        return value
    }

    static func search(folder: URL, identity: RootIdentity, words: String) async -> Outcome? {
        guard folder.isFileURL, let exact = allowedQuery(words), !Task.isCancelled else { return nil }
        let granted = folder.startAccessingSecurityScopedResource()
        defer { if granted { folder.stopAccessingSecurityScopedResource() } }
        guard identity.matches(folder) else { return nil }
        let root = URL(fileURLWithPath: identity.path, isDirectory: true)
        let query = NSMetadataQuery()
        query.searchScopes = [root]
        query.predicate = NSPredicate(format: "%K CONTAINS[cd] %@ OR %K CONTAINS[cd] %@",
                                      NSMetadataItemFSNameKey, exact, "kMDItemTextContent", exact)
        guard query.start() else { return nil }
        defer { query.stop() }
        for _ in 0..<maximumPolls {
            do { try await Task.sleep(nanoseconds: 100_000_000) } catch { return nil }
            guard !Task.isCancelled else { return nil }
            if !query.isGathering {
                query.disableUpdates()
                let result = collect(query, under: root)
                query.enableUpdates()
                return identity.matches(folder) ? result : nil
            }
        }
        return nil
    }

    private static func collect(_ query: NSMetadataQuery, under folder: URL) -> Outcome {
        let scanLimit = min(query.resultCount, maximum * 4)
        var found: [URL] = []
        var unique: Set<URL> = []
        for index in 0..<scanLimit {
            guard let item = query.result(at: index) as? NSMetadataItem,
                  let file = item.value(forAttribute: NSMetadataItemURLKey) as? URL,
                  let checked = checkedFile(file, under: folder), unique.insert(checked).inserted else { continue }
            found.append(checked)
            if found.count == maximum { break }
        }
        return Outcome(files: found, reachedLimit: found.count == maximum || query.resultCount > scanLimit)
    }

    static func checkedFile(_ file: URL, under folder: URL? = nil) -> URL? {
        let suffix = file.pathExtension.lowercased()
        guard file.isFileURL, plainExtensions.contains(suffix) || AttachmentPreviewWorker.documentExtensions.contains(suffix)
              || (folder == nil && suffix == "eml") else { return nil }
        let exact = file.standardizedFileURL
        guard exact.resolvingSymlinksInPath() == exact,
              let values = try? exact.resourceValues(forKeys: [.isRegularFileKey, .volumeIsLocalKey, .isUbiquitousItemKey]),
              values.isRegularFile == true, values.volumeIsLocal == true, values.isUbiquitousItem != true else { return nil }
        if let folder {
            let root = folder.standardizedFileURL.resolvingSymlinksInPath().pathComponents
            guard exact.pathComponents.count > root.count, exact.pathComponents.starts(with: root) else { return nil }
        }
        return exact
    }
}
