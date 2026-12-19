#if os(macOS)
import Darwin
import Foundation
import Security

/// Starts the Core as a child process of the app and hands it a one-time bootstrap code over the child's standard input: a pipe only the app and that child hold. The code is never on a
/// command line, in the environment, in a file or in a log, and lives in this object's memory until `forgetCode()`. Mirrors `core/src/atlas_core/launcher.py` (the verified Python
/// counterpart, tested with a real child process). Exercised against the real Core by `EndToEndTests` on the macOS CI runner.
///
/// Lifecycle: `start` is idempotent (a second call while the child runs does nothing) and first reaps a Core a previous app instance left behind (recorded in a pid file next to the socket, and
/// only if that pid still runs this Core); `stop` asks the child to terminate, waits, kills it if it does not, and reaps it. The Core also stops by itself when its parent is gone.
public final class CoreLauncher {
    /// The Core's exit status when the Keychain is locked (`serve.EXIT_NEEDS_SIGNIN`).
    public static let needsOwnerSignInStatus: Int32 = 6
    /// The Core's exit status when the account's store keys belong to another data folder (`serve.EXIT_NOT_KEY_OWNER`).
    public static let notKeyOwnerStatus: Int32 = 8
    public static let privateSocketUnavailableStatus: Int32 = 9
    public private(set) var bootstrapCode: String?
    private var process: Process?
    private let executable: URL?
    private let arguments: [String]

    /// A packaged app only uses its own runtime. Development may explicitly supply a test interpreter.
    public static func runtime(requiresBundled: Bool, bundled: URL?, development: URL?) -> (executable: URL?, flags: [String]) {
        if requiresBundled { return (bundled, ["-I", "-B"]) }
        if let development { return (development, []) }
        if let bundled { return (bundled, ["-I", "-B"]) }
        return (URL(fileURLWithPath: "/usr/bin/python3"), [])
    }

    /// Only the bundle may supply a packaged app's trust key. No key means local inference is unavailable, not a fallback to a mutable key.
    public static func modelTrustArguments(requiresBundled: Bool, bundledKey: URL?, developmentKey: URL) -> [String] {
        guard let key = requiresBundled ? bundledKey : developmentKey else { return [] }
        return ["--manifest-pubkey", key.path]
    }

    /// The executable may be missing in a damaged bundle; start then fails before touching Core state.
    public init(executable: URL?, arguments: [String]) { self.executable = executable; self.arguments = arguments }

    /// A random code of 32 characters from the alphabet the Core accepts (`[A-Za-z0-9_-]{16,64}`).
    static func makeCode() throws -> String {
        var bytes = [UInt8](repeating: 0, count: 24)
        guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { throw AtlasError.local("no random code") }
        return Data(bytes).base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }

    /// Where the running Core's pid is recorded, next to its socket, so a relaunched app can find and stop a Core its predecessor left behind.
    private func pidFile(_ socket: String) -> URL { URL(fileURLWithPath: socket).deletingLastPathComponent().appendingPathComponent("core.pid") }

    private static func isRunning(_ pid: Int32) -> Bool { pid > 1 && (kill(pid, 0) == 0 || errno == EPERM) }

    /// What the launcher writes next to the socket, and checks before it ever signals a process: the pid, WHEN that process started, and the exact socket and data folder it was started for.
    /// A pid alone is not an identity (pids are reused); an older plain-number file is not trusted at all.
    struct Recorded: Codable, Equatable {
        let pid: Int32
        let started: String
        let socket: String
        let dataDir: String
    }

    /// The start time and the full command line of a process, or nil if there is no such process. A seam so tests can show a process changing underneath the launcher.
    nonisolated(unsafe) static var identify: (Int32) -> (started: String, command: String)? = { pid in
        func ps(_ field: String) -> String? {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: "/bin/ps")
            p.arguments = ["-ww", "-p", String(pid), "-o", field + "="]  // -ww: the whole command line, never cut to a screen width
            let out = Pipe()
            p.standardOutput = out
            p.standardError = FileHandle.nullDevice
            do { try p.run() } catch { return nil }
            let data = out.fileHandleForReading.readDataToEndOfFile()
            p.waitUntilExit()
            let text = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            return text.isEmpty ? nil : text
        }
        guard let started = ps("lstart"), let command = ps("command") else { return nil }
        return (started, command)
    }

    nonisolated(unsafe) static var sendSignal: (Int32, Int32) -> Int32 = { Darwin.kill($0, $1) }
    nonisolated(unsafe) static var termGrace: Double = 10

    /// This process is the Core this app started for this socket and data folder: same start time as recorded, and the command line ends with exactly `--data-dir <folder> --socket <socket>`.
    static func verified(_ record: Recorded, socket: String) -> Bool {
        guard record.pid > 1, record.socket == socket, !record.started.isEmpty, let now = identify(record.pid), now.started == record.started else { return false }
        return now.command.contains("atlas_core.serve") && now.command.hasSuffix("--data-dir \(record.dataDir) --socket \(socket)")
    }

    static func isAnswering(socket path: String) -> Bool {
        let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { close(fd) }
        guard fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else { return false }
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let bytes = Array(path.utf8CString)
        guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else { return false }
        withUnsafeMutableBytes(of: &address.sun_path) { buffer in for (i, byte) in bytes.enumerated() { buffer[i] = UInt8(bitPattern: byte) } }
        let length = socklen_t(MemoryLayout<sockaddr_un>.size)
        return withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.connect(fd, $0, length) == 0 } }
    }

    private static func readPIDRecord(_ file: URL) -> Recorded? {
        let descriptor = open(file.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
        guard descriptor >= 0 else { return nil }
        let input = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        var info = stat()
        guard fstat(descriptor, &info) == 0, info.st_uid == geteuid(), info.st_nlink == 1,
              (info.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG), info.st_size > 0, info.st_size <= 4096,
              let data = try? input.read(upToCount: 4097), data.count <= 4096 else { return nil }
        return try? JSONDecoder().decode(Recorded.self, from: data)
    }

    /// Only a live process verified against this socket AND the requested data folder can be reaped.
    /// The app never removes the socket. Core validates and replaces only its stale socket while holding the data-folder lock.
    func reapLeftovers(socket: String, dataDir: String) throws {
        var node = stat()
        if lstat(socket, &node) == 0 {
            guard node.st_uid == geteuid(), (node.st_mode & mode_t(S_IFMT)) == mode_t(S_IFSOCK) else {
                throw AtlasError.local("private_socket_unavailable")
            }
        } else if errno != ENOENT {
            throw AtlasError.local("private_socket_unavailable")
        }
        let file = pidFile(socket)
        if let record = Self.readPIDRecord(file), record.dataDir == dataDir,
           Self.isRunning(record.pid), Self.verified(record, socket: socket) {
            _ = Self.sendSignal(record.pid, SIGTERM)
            var waited = 0.0
            while Self.isRunning(record.pid), waited < Self.termGrace { Thread.sleep(forTimeInterval: 0.1); waited += 0.1 }
            if Self.isRunning(record.pid), Self.verified(record, socket: socket) {
                _ = Self.sendSignal(record.pid, SIGKILL)
                Thread.sleep(forTimeInterval: 0.2)
            }
        }
        if Self.isAnswering(socket: socket) { throw AtlasError.local("private_socket_unavailable") }
    }

    /// Save a fresh record without following or overwriting unknown pid-file occupants.
    private static func storePIDRecord(_ record: Recorded, at file: URL) -> Bool {
        guard !record.started.isEmpty, let data = try? JSONEncoder().encode(record), data.count <= 4096 else { return false }
        let descriptor = open(file.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
        guard descriptor >= 0 else { return false }
        let output = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
        do {
            try output.write(contentsOf: data)
            try output.synchronize()
            return true
        } catch {
            return false
        }
    }

    /// Another launch might already have replaced the record; only remove a record we still own.
    private static func clearPIDRecord(_ record: Recorded, at file: URL) {
        guard readPIDRecord(file) == record else { return }
        _ = unlink(file.path)
    }

    public func start(dataDir: String, socket: String, timeoutSeconds: Double = 60, holdAppleSources: Bool = false) throws {
        if let running = process, running.isRunning { return }  // already started: starting twice must not start a second Core on the same folder
        guard let executable else { throw AtlasError.local("bundled runtime unavailable") }
        try reapLeftovers(socket: socket, dataDir: dataDir)
        let file = pidFile(socket)
        if let previous = Self.readPIDRecord(file), previous.socket == socket, previous.dataDir == dataDir,
           !Self.isRunning(previous.pid) {
            Self.clearPIDRecord(previous, at: file)
        }
        let code = try Self.makeCode()
        let child = Process()
        child.executableURL = executable
        child.arguments = arguments + (holdAppleSources ? ["--hold-apple-sources"] : []) + ["--data-dir", dataDir, "--socket", socket]
        let input = Pipe(), output = Pipe()
        child.standardInput = input
        child.standardOutput = output
        child.standardError = FileHandle.nullDevice
        signal(SIGPIPE, SIG_IGN)  // a Core that has already exited must not take this app down when the code is written to its closed input
        try child.run()
        try? FileManager.default.createDirectory(at: pidFile(socket).deletingLastPathComponent(), withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])  // the Core makes this folder a moment later; the record must not wait for it
        let record = Recorded(pid: child.processIdentifier, started: Self.identify(child.processIdentifier)?.started ?? "", socket: socket, dataDir: dataDir)
        let savedRecord = Self.storePIDRecord(record, at: file)
        do { try input.fileHandleForWriting.write(contentsOf: Data((code + "\n").utf8)) } catch { /* the child is gone: the wait below reports how it ended */ }
        try? input.fileHandleForWriting.close()
        let ready = DispatchSemaphore(value: 0)
        var seen = Data()
        DispatchQueue.global().async {
            while !seen.contains(Data("READY".utf8)) {
                let block = output.fileHandleForReading.availableData
                if block.isEmpty { break }
                seen.append(block)
            }
            ready.signal()
        }
        guard ready.wait(timeout: .now() + timeoutSeconds) == .success, seen.contains(Data("READY".utf8)) else {
            child.terminate()
            let deadline = Date().addingTimeInterval(10)
            while child.isRunning, Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
            if child.isRunning { kill(child.processIdentifier, SIGKILL) }
            child.waitUntilExit()  // a Core that did not become ready is stopped and reaped, never left behind
            if savedRecord { Self.clearPIDRecord(record, at: file) }
            // exit code 6: the Keychain would not give the store keys, which is the normal state of a Mac that restarted and has not been signed in to (FileVault stays on; no auto-login)
            // exit code 8: the store keys belong to another Atlas data folder on this Mac, so this one is not opened under them
            switch child.terminationStatus {
            case CoreLauncher.needsOwnerSignInStatus: throw AtlasError.local("Mac needs owner sign-in")
            case CoreLauncher.notKeyOwnerStatus: throw AtlasError.local("another Atlas data folder uses this Mac's keys")
            case CoreLauncher.privateSocketUnavailableStatus: throw AtlasError.local("private_socket_unavailable")
            default: throw AtlasError.local("the Core did not start")
            }
        }
        process = child
        bootstrapCode = code
        pidOwnership = savedRecord ? (file, record) : nil
    }

    /// Call once the owner is enrolled: the code is spent and must not linger.
    public func forgetCode() { bootstrapCode = nil }
    private var pidOwnership: (path: URL, record: Recorded)?

    /// Ask the Core to stop (it shuts down cleanly on SIGTERM), wait for it, kill it if it does not, and reap it so no process or zombie is left.
    public func stop() {
        guard let child = process else { return }
        if child.isRunning {
            child.terminate()
            let deadline = Date().addingTimeInterval(15)
            while child.isRunning, Date() < deadline { Thread.sleep(forTimeInterval: 0.05) }
            if child.isRunning { kill(child.processIdentifier, SIGKILL) }
        }
        child.waitUntilExit()
        process = nil
        if let owned = pidOwnership { Self.clearPIDRecord(owned.record, at: owned.path) }
        pidOwnership = nil
    }

    public var isRunning: Bool { process?.isRunning ?? false }
    public var processID: Int32? { process.map { $0.processIdentifier } }
}
#endif
