import Darwin
import Foundation

/// Starts, waits for and stops the Atlas Core for this Mac, from the Atlas checkout at `repoPath` (no Terminal step).
/// The Core runs from a per-user LaunchAgent (`com.atlas.core`) that starts it at login and restarts it if it stops. The app writes that
/// LaunchAgent on first launch and loads it. Only when the LaunchAgent cannot be loaded does the app start the Core as its own child process,
/// which is then stopped when the app quits. Nothing from the Core or the enrolment is logged here.
@MainActor
final class CoreSupervisor {
    static let shared = CoreSupervisor()

    /// The Atlas checkout. `build_app.sh` documents this path; the Core runs from `.venv/bin/python3` inside it.
    static let repoPath = NSHomeDirectory() + "/atlas"
    /// The data folder for the Core; the same folder `apps/host/run_core.py` and `first_owner.py` use.
    static let dataDir = NSHomeDirectory() + "/Library/Application Support/Atlas/Core"
    /// The per-user LaunchAgent that keeps the Core running (label and file name).
    static let agentLabel = "com.atlas.core"
    static let agentPlistURL = URL(fileURLWithPath: NSHomeDirectory() + "/Library/LaunchAgents/com.atlas.core.plist")

    /// The environment the set-up made (`.atlas-venv`), or the developer one (`.venv`).
    private var python: String {
        let made = CoreSupervisor.repoPath + "/.atlas-venv/bin/python3"
        return FileManager.default.isExecutableFile(atPath: made) ? made : CoreSupervisor.repoPath + "/.venv/bin/python3"
    }
    private var core: Process?
    private var agentDomain: String { "gui/\(getuid())" }
    private var agentService: String { agentDomain + "/" + CoreSupervisor.agentLabel }

    /// Keeps the Core's optional remote relay bound only to this Mac's live Tailscale IPv4 address.
    /// This is app-managed; the owner never has to run the connect_iphone shell script.
    @discardableResult
    private func configureTailscaleRelay() -> Bool {
        let candidates = [
            "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
            NSHomeDirectory() + "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
        ]
        let executable = candidates.first { FileManager.default.isExecutableFile(atPath: $0) }
        var desired: String?
        if let executable {
            let process = Process()
            let output = Pipe()
            process.executableURL = URL(fileURLWithPath: executable)
            process.arguments = ["ip", "-4"]
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            if (try? process.run()) != nil {
                let data = output.fileHandleForReading.readDataToEndOfFile()
                process.waitUntilExit()
                if process.terminationStatus == 0, let text = String(data: data, encoding: .utf8) {
                    let host = text.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
                    let parts = host.split(separator: ".", omittingEmptySubsequences: false)
                    let octets = parts.compactMap { UInt8($0) }
                    if octets.count == 4, octets[0] == 100, (64...127).contains(octets[1]) {
                        desired = host + ":8766"
                    }
                }
            }
        }
        let addressFile = URL(fileURLWithPath: Self.dataDir, isDirectory: true).appendingPathComponent("phone-address")
        let current = (try? String(contentsOf: addressFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
        guard current != desired else { return false }
        do {
            try FileManager.default.createDirectory(at: addressFile.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            if let desired {
                if FileManager.default.fileExists(atPath: addressFile.path) {
                    try FileManager.default.removeItem(at: addressFile)
                }
                guard FileManager.default.createFile(atPath: addressFile.path, contents: Data((desired + "\n").utf8),
                                                     attributes: [.posixPermissions: 0o600]) else { return false }
            } else if FileManager.default.fileExists(atPath: addressFile.path) {
                try FileManager.default.removeItem(at: addressFile)
            }
            return true
        } catch {
            return false
        }
    }

    /// The arguments the Core starts with. The LaunchAgent and the app's own fallback process use the same ones.
    private var coreArguments: [String] {
        [CoreSupervisor.repoPath + "/apps/host/run_core.py", "--data-dir", CoreSupervisor.dataDir]
    }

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

    /// Connects straight to the Core if its socket already answers. Otherwise loads the LaunchAgent, and starts the Core as a child
    /// process only if the LaunchAgent cannot be loaded. Then waits (bounded) until the socket answers.
    func ensureRunning() async -> Bool {
        let relayChanged = configureTailscaleRelay()
        if Self.socketAnswers() {
            guard relayChanged else { return true }
            _ = await Self.launchctl(["bootout", agentService])
            stop()
            for _ in 0..<20 {
                if !Self.socketAnswers() { break }
                try? await Task.sleep(nanoseconds: 250_000_000)
            }
        }
        try? FileManager.default.createDirectory(
            atPath: Self.dataDir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let agentLoaded = await installAgent()
        if !agentLoaded, core?.isRunning != true {
            guard FileManager.default.isExecutableFile(atPath: python) else { return false }
            let process = Process()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = coreArguments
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

    /// Settings (More): stops the Core (the LaunchAgent's and any fallback child), waits for its socket to close, then starts it again
    /// through the same path as launch. True when the socket answers afterwards.
    func restart() async -> Bool {
        _ = await Self.launchctl(["bootout", agentService])
        stop()
        for _ in 0..<20 {
            if !Self.socketAnswers() { break }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        return await ensureRunning()
    }

    /// Stops the fallback Core this app started as a child process, if any. The LaunchAgent's Core is left running.
    func stop() {
        core?.terminate()
        core = nil
    }

    /// Writes the LaunchAgent and loads it. Does nothing when it is already loaded with the same property list.
    /// True when the LaunchAgent is loaded afterwards.
    private func installAgent() async -> Bool {
        guard FileManager.default.isExecutableFile(atPath: python) else { return false }
        let loaded = await Self.launchctl(["print", agentService]) == 0
        let data = agentPropertyList()
        if loaded, let existing = try? Data(contentsOf: Self.agentPlistURL), existing == data { return true }
        if loaded { _ = await Self.launchctl(["bootout", agentService]) }
        do {
            try FileManager.default.createDirectory(
                at: Self.agentPlistURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: Self.agentPlistURL, options: .atomic)
        } catch { return false }
        return await Self.launchctl(["bootstrap", agentDomain, Self.agentPlistURL.path]) == 0
    }

    /// The LaunchAgent property list: the same Python and arguments as the app's own start, run at login and restarted if it stops.
    /// Output goes to /dev/null, as it does for the app's own start.
    private func agentPropertyList() -> Data {
        let plist: [String: Any] = [
            "Label": Self.agentLabel,
            "ProgramArguments": [python] + coreArguments,
            "WorkingDirectory": Self.repoPath,
            "RunAtLoad": true,
            "KeepAlive": true,
            "StandardInPath": "/dev/null",
            "StandardOutPath": "/dev/null",
            "StandardErrorPath": "/dev/null",
        ]
        return (try? PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)) ?? Data()
    }

    /// Runs `/bin/launchctl` with the arguments, off the main thread, and returns its exit status (-1 if it cannot start).
    private static func launchctl(_ arguments: [String]) async -> Int32 {
        await withCheckedContinuation { continuation in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
            process.arguments = arguments
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            process.terminationHandler = { finished in
                continuation.resume(returning: finished.terminationStatus)
            }
            do { try process.run() } catch { continuation.resume(returning: -1) }
        }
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
