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

    /// The address this app last wrote to `phone-address`. Only that value is ever replaced or removed; one the owner saved is left alone.
    private static let writtenRelayKey = "atlas.native.relayAddressWritten"

    /// The owner's "Connect iPhone" switch. Off by default; a phone set up earlier (a saved `phone-address`) counts as on.
    private static let relaySwitchKey = "atlas.native.connectIPhone"
    private static var relayAddressFile: URL { URL(fileURLWithPath: dataDir, isDirectory: true).appendingPathComponent("phone-address") }
    var phoneRelayOn: Bool {
        UserDefaults.standard.bool(forKey: Self.relaySwitchKey) || FileManager.default.fileExists(atPath: Self.relayAddressFile.path)
    }

    /// Sets the switch and restarts the Core. Off removes the saved address, so the relay is not opened again. True when the Core answers.
    func setPhoneRelay(_ on: Bool) async -> Bool {
        UserDefaults.standard.set(on, forKey: Self.relaySwitchKey)
        if !on {
            try? FileManager.default.removeItem(at: Self.relayAddressFile)
            UserDefaults.standard.removeObject(forKey: Self.writtenRelayKey)
        }
        return await restart()
    }

    /// While the switch is on, keeps the Core's remote relay bound to this Mac's live Tailscale IPv4 address.
    /// This is app-managed; the owner never has to run the connect_iphone shell script. True when the saved address changed.
    private func configureTailscaleRelay() async -> Bool {
        guard phoneRelayOn else { return false }
        UserDefaults.standard.set(true, forKey: Self.relaySwitchKey)  // an earlier set-up stays on while Tailscale is briefly off
        let desired = await Task.detached(priority: .userInitiated) { CoreSupervisor.tailscaleAddress() }.value.map { $0 + ":8766" }
        let addressFile = Self.relayAddressFile
        let current = (try? String(contentsOf: addressFile, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
        let written = UserDefaults.standard.string(forKey: Self.writtenRelayKey)
        guard current != desired, current == nil || current == written else { return false }
        do {
            if let desired {
                try FileManager.default.createDirectory(at: addressFile.deletingLastPathComponent(), withIntermediateDirectories: true,
                                                        attributes: [.posixPermissions: 0o700])
                try Data((desired + "\n").utf8).write(to: addressFile, options: .atomic)
                try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: addressFile.path)
                UserDefaults.standard.set(desired, forKey: Self.writtenRelayKey)
            } else {
                // The app's own address is stale without Tailscale, and the Core would wait for it at start.
                guard current != nil else { return false }
                try FileManager.default.removeItem(at: addressFile)
                UserDefaults.standard.removeObject(forKey: Self.writtenRelayKey)
            }
            return true
        } catch {
            return false
        }
    }

    /// Asks the Tailscale app for this Mac's tailnet address. Blocks, so it runs off the main thread; a tool that does not answer is ended.
    private nonisolated static func tailscaleAddress() -> String? {
        let candidates = [
            "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
            NSHomeDirectory() + "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
        ]
        guard let executable = candidates.first(where: { FileManager.default.isExecutableFile(atPath: $0) }) else { return nil }
        let process = Process()
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = ["ip", "-4"]
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        guard (try? process.run()) != nil else { return nil }
        DispatchQueue.global().asyncAfter(deadline: .now() + 5) { if process.isRunning { process.terminate() } }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard process.terminationStatus == 0, let text = String(data: data, encoding: .utf8) else { return nil }
        let host = text.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
        let octets = host.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        guard octets.count == 4, octets[0] == 100, (64...127).contains(octets[1]) else { return nil }
        return host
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
        let relayChanged = await configureTailscaleRelay()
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
