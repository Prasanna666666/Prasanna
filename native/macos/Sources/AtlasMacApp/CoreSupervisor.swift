import Darwin
import Foundation

/// Starts, waits for and stops the Atlas Core for this Mac app, from the Atlas checkout at `repoPath` (no Terminal step).
/// The Core runs as a child process of the app and is stopped when the app quits. Nothing from the Core or the enrolment is logged here.
@MainActor
final class CoreSupervisor {
    static let shared = CoreSupervisor()

    /// The Atlas checkout. `build_app.sh` documents this path; the Core runs from `.venv/bin/python3` inside it.
    static let repoPath = NSHomeDirectory() + "/atlas"
    /// The data folder for the Core; the same folder `apps/host/run_core.py` and `first_owner.py` use.
    static let dataDir = NSHomeDirectory() + "/Library/Application Support/Atlas/Core"

    private var python: String { CoreSupervisor.repoPath + "/.venv/bin/python3" }
    private var core: Process?

    /// Runs `apps/host/first_owner.py` once for this key. True only when it exits with status 0.
    func enrol(clientID: String, publicKey: String) async -> Bool {
        guard FileManager.default.isExecutableFile(atPath: python) else { return false }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [
            Self.repoPath + "/apps/host/first_owner.py",
            "--data-dir", Self.dataDir,
            "--client-id", clientID,
            "--public-key", publicKey,
        ]
        process.currentDirectoryURL = URL(fileURLWithPath: Self.repoPath)
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        return await withCheckedContinuation { continuation in
            process.terminationHandler = { finished in
                continuation.resume(returning: finished.terminationStatus == 0)
            }
            do { try process.run() } catch { continuation.resume(returning: false) }
        }
    }

    /// Starts the Core unless its socket already answers, then waits (bounded) until it does.
    func ensureRunning() async -> Bool {
        if Self.socketAnswers() { return true }
        if core?.isRunning != true {
            guard FileManager.default.isExecutableFile(atPath: python) else { return false }
            try? FileManager.default.createDirectory(
                atPath: Self.dataDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let process = Process()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = [Self.repoPath + "/apps/host/run_core.py", "--data-dir", Self.dataDir]
            process.currentDirectoryURL = URL(fileURLWithPath: Self.repoPath)
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            do { try process.run() } catch { return false }
            core = process
        }
        for _ in 0..<60 {
            if Self.socketAnswers() { return true }
            try? await Task.sleep(nanoseconds: 500_000_000)
        }
        return false
    }

    /// Stops the Core this app started, if any.
    func stop() {
        core?.terminate()
        core = nil
    }

    /// True when a connection to the Core's owner socket is accepted now. Sends nothing.
    static func socketAnswers() -> Bool {
        let descriptor = socket(AF_UNIX, SOCK_STREAM, 0)
        guard descriptor >= 0 else { return false }
        defer { close(descriptor) }
        var address = sockaddr_un()
        let capacity = MemoryLayout.size(ofValue: address.sun_path)
        let path = OwnerEnrolment.socketPath
        guard path.utf8.count < capacity else { return false }
        address.sun_family = sa_family_t(AF_UNIX)
        #if os(macOS)
        address.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
        #endif
        _ = withUnsafeMutablePointer(to: &address.sun_path) { pointer in
            pointer.withMemoryRebound(to: CChar.self, capacity: capacity) { strcpy($0, path) }
        }
        let length = socklen_t(MemoryLayout<sockaddr_un>.size)
        return withUnsafePointer(to: &address) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(descriptor, $0, length) == 0 }
        }
    }
}
