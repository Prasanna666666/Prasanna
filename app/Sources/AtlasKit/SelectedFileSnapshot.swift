import Darwin
import Foundation

/// A one-time read of an explicitly chosen file. Never follows the final link, waits on a pipe,
/// returns a truncated sample, or keeps the selection open after reading.
public enum SelectedFileSnapshot {
    public struct TooLarge: Error {}

    public struct Version: Equatable, Sendable {
        private let device: Int64
        private let inode: UInt64
        private let size: Int64
        private let modifiedSeconds: Int64
        private let modifiedNanos: Int64
        private let changedSeconds: Int64
        private let changedNanos: Int64

        fileprivate init(_ info: stat) {
            device = Int64(info.st_dev)
            inode = UInt64(info.st_ino)
            size = Int64(info.st_size)
            modifiedSeconds = Int64(info.st_mtimespec.tv_sec)
            modifiedNanos = Int64(info.st_mtimespec.tv_nsec)
            changedSeconds = Int64(info.st_ctimespec.tv_sec)
            changedNanos = Int64(info.st_ctimespec.tv_nsec)
        }
    }

    public static func isCurrent(_ version: Version, at url: URL) -> Bool {
        guard url.isFileURL, !url.path.utf8.contains(0) else { return false }
        var info = stat()
        return Darwin.lstat(url.path, &info) == 0 && (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG)
            && Version(info) == version
    }

    public static func read(_ url: URL, maxBytes: Int) throws -> Data {
        try readVersioned(url, maxBytes: maxBytes).data
    }

    public static func readVersioned(_ url: URL, maxBytes: Int) throws -> (data: Data, version: Version) {
        guard url.isFileURL, !url.path.utf8.contains(0), (1..<Int.max).contains(maxBytes) else {
            throw AtlasError.core(code: "invalid_request")
        }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let fd = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { throw AtlasError.core(code: "invalid_request") }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }

        var before = stat(), after = stat(), selected = stat()
        guard fstat(fd, &before) == 0, (before.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG),
              before.st_size > 0 else { throw AtlasError.core(code: "invalid_request") }
        guard before.st_size <= off_t(maxBytes) else { throw TooLarge() }
        guard let bytes = try? handle.read(upToCount: maxBytes + 1) else {
            throw AtlasError.core(code: "invalid_request")
        }
        guard fstat(fd, &after) == 0, Darwin.lstat(url.path, &selected) == 0, bytes.count == Int(before.st_size),
              same(before, after), same(before, selected) else { throw AtlasError.core(code: "conflict") }
        return (bytes, Version(before))
    }

    private static func same(_ a: stat, _ b: stat) -> Bool {
        a.st_dev == b.st_dev && a.st_ino == b.st_ino && a.st_size == b.st_size
            && a.st_mtimespec.tv_sec == b.st_mtimespec.tv_sec && a.st_mtimespec.tv_nsec == b.st_mtimespec.tv_nsec
            && a.st_ctimespec.tv_sec == b.st_ctimespec.tv_sec && a.st_ctimespec.tv_nsec == b.st_ctimespec.tv_nsec
    }
}
