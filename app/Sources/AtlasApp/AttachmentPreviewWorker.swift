import AtlasKit
import CryptoKit
import Darwin
import Foundation

/// The helper receives a frozen, picked .eml snapshot over its private stdin. It receives
/// no path, account data or credentials and cannot return tools, links or actions.
enum AttachmentPreviewWorker {
    static let maxInput = 6_000_000
    static let maxDocumentInput = 2_000_000
    static let documentExtensions: Set<String> = ["docx", "odp", "ods", "odt", "pdf", "pptx", "xlsx"]
    private static let maxOutput = 4_200_000
    struct Reply: Decodable, Sendable {
        struct Choice: Decodable, Identifiable, Sendable {
            let path: String
            let name: String
            var id: String { path }
        }
        let status: String
        let reason: String?
        let snapshot: String?
        let path: String?
        let name: String?
        let choices: [Choice]?
        let blocked: Int?
        let text: String?
        let more_text: Bool?
        let scan_pages: [Int]?
        let scan_bytes: String?
        let format: String?
        let payload_digest: String?
    }

    enum Failure: Error { case unreadable, missingHelper, responseChanged }
    static var available: Bool {
        executable.map { FileManager.default.isExecutableFile(atPath: $0.path) } == true
    }

    private static var executable: URL? {
        Bundle.main.resourceURL?.appendingPathComponent("python/bin/python3")
    }

    static func snapshot(_ url: URL) throws -> Data {
        guard url.isFileURL, url.pathExtension.lowercased() == "eml" else { throw Failure.unreadable }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let descriptor = url.path.withCString { Darwin.open($0, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC) }
        guard descriptor >= 0 else { throw Failure.unreadable }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        defer { try? file.close() }
        var info = stat(), after = stat()
        guard fstat(descriptor, &info) == 0, (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG),
              (1...off_t(maxInput)).contains(info.st_size) else { throw Failure.unreadable }
        let raw = try collect(file, limit: maxInput)
        guard fstat(descriptor, &after) == 0, raw.count == Int(info.st_size), after.st_size == info.st_size,
              after.st_mtimespec.tv_sec == info.st_mtimespec.tv_sec,
              after.st_mtimespec.tv_nsec == info.st_mtimespec.tv_nsec else { throw Failure.unreadable }
        return raw
    }

    static func digest(_ input: Data) -> String {
        SHA256.hash(data: input).map { String(format: "%02x", $0) }.joined()
    }

    static func plainMessage(_ snapshot: Data) throws -> String {
        let response = try exchange(snapshot, ["message"])
        guard response.status == "message_read", response.snapshot == digest(snapshot),
              let text = response.text, text.utf8.count <= ContextExcerpt.byteLimit else {
            throw Failure.responseChanged
        }
        return text
    }

    static func document(_ snapshot: Data, fileExtension: String) throws -> Reply {
        guard snapshot.count <= maxDocumentInput, documentExtensions.contains(fileExtension) else { throw Failure.unreadable }
        let suffix = "." + fileExtension
        let response = try exchange(snapshot, ["document", suffix])
        guard response.status == "document_read", response.format == suffix, response.snapshot == digest(snapshot),
              let text = response.text, text.utf8.count <= ContextExcerpt.byteLimit else { throw Failure.responseChanged }
        return response
    }

    static func list(_ snapshot: Data) throws -> Reply {
        let response = try exchange(snapshot, ["list"])
        if response.status == "listed" {
            guard response.snapshot == digest(snapshot), let choices = response.choices,
                  choices.count <= 96, Set(choices.map(\.path)).count == choices.count else { throw Failure.responseChanged }
        } else if response.status != "refused" { throw Failure.responseChanged }
        return response
    }

    static func preview(_ snapshot: Data, choice: Reply.Choice) throws -> Reply {
        let fingerprint = digest(snapshot)
        let response = try exchange(snapshot, ["preview", fingerprint, choice.path])
        guard response.status == "refused" ||
            (response.snapshot == fingerprint && response.path == choice.path && response.name == choice.name) else {
            throw Failure.responseChanged
        }
        return response
    }

    private static func collect(_ input: FileHandle, limit: Int) throws -> Data {
        var result = Data()
        while let block = try input.read(upToCount: 65_536), !block.isEmpty {
            try Task.checkCancellation()
            guard result.count + block.count <= limit else { throw Failure.unreadable }
            result.append(block)
        }
        return result
    }

    private static func exchange(_ snapshot: Data, _ arguments: [String]) throws -> Reply {
        try Task.checkCancellation()
        guard let executable, available else { throw Failure.missingHelper }
        let process = Process(), input = Pipe(), output = Pipe()
        process.executableURL = executable
        process.arguments = ["-I", "-B", "-m", "atlas_core.attachment_review_cli"] + arguments
        process.currentDirectoryURL = URL(fileURLWithPath: "/", isDirectory: true)
        process.environment = ["PATH": "/usr/bin:/bin", "LC_ALL": "C"]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        try process.run()
        try? input.fileHandleForReading.close()
        try? output.fileHandleForWriting.close()
        let timeout = DispatchWorkItem { if process.isRunning { process.terminate() } }
        DispatchQueue.global().asyncAfter(deadline: .now() + 25, execute: timeout)
        defer {
            timeout.cancel()
            try? input.fileHandleForWriting.close()
            try? output.fileHandleForReading.close()
            if process.isRunning { process.terminate(); process.waitUntilExit() }
        }
        // The helper reads its complete bounded input before constructing a result.
        try input.fileHandleForWriting.write(contentsOf: snapshot)
        try input.fileHandleForWriting.close()
        let bytes = try collect(output.fileHandleForReading, limit: maxOutput)
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw Failure.unreadable }
        return try JSONDecoder().decode(Reply.self, from: bytes)
    }
}
