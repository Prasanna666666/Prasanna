import CryptoKit
import XCTest
@testable import AtlasKit

final class PackagedRuntimeTests: XCTestCase {
    func testPackagedModelTrustNeverFallsBackToApplicationSupport() {
        let pinned = URL(fileURLWithPath: "/bundle/AtlasModel/manifest.pub")
        let mutable = URL(fileURLWithPath: "/support/models/manifest.pub")
        XCTAssertEqual(CoreLauncher.modelTrustArguments(requiresBundled: true, bundledKey: pinned, developmentKey: mutable), ["--manifest-pubkey", pinned.path])
        XCTAssertEqual(CoreLauncher.modelTrustArguments(requiresBundled: true, bundledKey: nil, developmentKey: mutable), [])
        XCTAssertEqual(CoreLauncher.modelTrustArguments(requiresBundled: false, bundledKey: nil, developmentKey: mutable), ["--manifest-pubkey", mutable.path])
    }

    func testPackagedRuntimeNeverUsesADevelopmentInterpreter() {
        let bundled = URL(fileURLWithPath: "/bundle/Contents/Resources/python/bin/python3")
        let override = URL(fileURLWithPath: "/development/bin/python3")
        let packaged = CoreLauncher.runtime(requiresBundled: true, bundled: bundled, development: override)
        XCTAssertEqual(packaged.executable, bundled)
        XCTAssertEqual(packaged.flags, ["-I", "-B"])
        XCTAssertNil(CoreLauncher.runtime(requiresBundled: true, bundled: nil, development: override).executable)
        XCTAssertEqual(CoreLauncher.runtime(requiresBundled: false, bundled: bundled, development: override).executable, override)
        XCTAssertEqual(LaunchState.from(launchError: "bundled runtime unavailable").message, "This copy of Atlas is incomplete. Reinstall Atlas and open it again.")
    }
}

/// These tests launch the production host. Read its Keychain inventory from the
/// installed Core so a newly added store cannot leak into the next test.
enum CoreTestKeychain {
    static func verifyEmpty(python: String) throws { try run(python: python, operation: "check") }

    static func clean(python: String) {
        do { try run(python: python, operation: "clean") }
        catch { XCTFail("Could not remove the Core test's Keychain items") }
    }

    private static func run(python: String, operation: String) throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = ["-c", """
            import sys
            from atlas_core.host import KEY_NAMES
            from atlas_core.macos import KeychainAnchor, KeychainItems
            from atlas_core.keyrestore import JOURNAL_ITEM, OWNER_ITEM

            items = KeychainItems()
            services = [f"atlas-{name}" for name in KEY_NAMES]
            services += ["atlas-model-record", KeychainAnchor.SERVICE, OWNER_ITEM, JOURNAL_ITEM]
            if sys.argv[1] == "check":
                sys.exit(1 if any(items.read(service) is not None for service in services) else 0)
            for service in services:
                items.delete(service)
            """, operation]
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try process.run()
        process.waitUntilExit()
        _ = try XCTUnwrap(process.terminationStatus == 0 ? true : nil, "The Core integration test needs a clean, accessible Keychain")
    }
}

/// The real Swift launcher and client against the real Python Core over a Unix
/// socket. CI supplies the installed Core through ATLAS_CI_PYTHON.
final class EndToEndTests: XCTestCase {
    func testTheSwiftLauncherStartsARealCoreAndTheSwiftClientEnrolsActsAsOwnerAndSurvivesARestart() throws {
        let environment = ProcessInfo.processInfo.environment
        if environment["CI"] != nil { XCTAssertNotNil(environment["ATLAS_CI_PYTHON"], "on CI this test must run, not be skipped") }  // GitHub Actions sets CI
        guard let python = environment["ATLAS_CI_PYTHON"] else { throw XCTSkip("ATLAS_CI_PYTHON is not set") }
        let base = URL(fileURLWithPath: "/tmp/atl" + UUID().uuidString.prefix(8).lowercased())  // a Unix socket path must stay under 104 bytes
        let dataDir = base.appendingPathComponent("core").path, socket = base.appendingPathComponent("run/core.sock").path
        try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        let documents = base.appendingPathComponent("documents")
        try FileManager.default.createDirectory(at: documents, withIntermediateDirectories: true)
        try CoreTestKeychain.verifyEmpty(python: python)
        let launcher = CoreLauncher(executable: URL(fileURLWithPath: python), arguments: ["-m", "atlas_core.serve", "--documents-source", "documents=\(documents.path)"])
        defer {
            launcher.stop()
            CoreTestKeychain.clean(python: python)
            try? FileManager.default.removeItem(at: base)
        }

        try launcher.start(dataDir: dataDir, socket: socket)
        let code = try XCTUnwrap(launcher.bootstrapCode)
        XCTAssertGreaterThanOrEqual(code.count, 16)

        let signer = Curve25519.Signing.PrivateKey()
        let intruder = CoreClient(socketPath: socket, signer: Curve25519.Signing.PrivateKey(), clientID: "intruder-swift-ci01")
        XCTAssertThrowsError(try intruder.enrolSelf(bootstrapCode: "wrong-code-wrong-code-0000"), "a wrong code must not enrol")

        let owner = CoreClient(socketPath: socket, signer: signer, clientID: "owner-swift-ci-0001")
        try owner.enrolSelf(bootstrapCode: code)
        launcher.forgetCode()
        XCTAssertNil(launcher.bootstrapCode)
        XCTAssertEqual((try owner.consent()["grants"] as? [Any])?.count, 0)  // signed, owner-only, over the real socket
        XCTAssertEqual(try owner.calculate("0.1 + 0.2"), .exact("0.3"))  // no model or source grant
        XCTAssertEqual(try owner.calculate("1 / 3"), .fraction("1/3", approximate: "0.333333"))
        XCTAssertEqual(try owner.calculate("10 ^ 40 + 1"), .exact("1" + String(repeating: "0", count: 39) + "1"))
        XCTAssertThrowsError(try owner.calculate("1 / 0"))
        XCTAssertEqual(try owner.mode(), "default")
        XCTAssertNil(try owner.latestBriefing())
        let schedule = try XCTUnwrap(BriefingSchedule(cadence: .weekly, hour: 8, minute: 15, weekday: 0))
        XCTAssertEqual(try owner.setBriefingSchedule(schedule).schedule, schedule)
        XCTAssertThrowsError(try intruder.briefingSchedule())
        let watchers = try owner.updateSourceWatcher("documents", change: .limits(cadenceMinutes: 23, dailyBudget: 5))
        XCTAssertEqual(watchers.first { $0.id == "documents" }?.state, .stopped)
        XCTAssertThrowsError(try intruder.sourceWatchers())

        // UC-035: a signed preview changes nothing, then only its two selected records change.
        for id in ["bulk-1", "bulk-2", "bulk-3"] {
            let result = try owner.act("notes.create", payload: ["id": id, "date": "2026-10-18T00:00:00Z", "title": "Draft \(id)", "fields": ["text": "Synthetic note"]])
            XCTAssertEqual(result["status"] as? String, "done")
        }
        func titles(_ client: CoreClient) throws -> Set<String> {
            guard case .loaded(let records) = RecordsOutcome.from(try client.records("notes")) else { return [] }
            return Set(records.map(\.title))
        }
        let selection = Set(["bulk-1", "bulk-2"])
        let before = try titles(owner)
        XCTAssertEqual(before, ["Draft bulk-1", "Draft bulk-2", "Draft bulk-3"])
        let preview = try XCTUnwrap(BulkPreview.from(owner.bulkPreview(domain: .notes, kind: .rename, ids: selection.sorted(), change: ["find": "Draft", "replace": "Ready"])))
        XCTAssertTrue(preview.matches(domain: .notes, kind: .rename, selected: selection))
        XCTAssertEqual(try titles(owner), before)
        let result = BulkChange.summary(try owner.bulkExecute(preview), domain: .notes)
        let bulkID = try XCTUnwrap(result.bulkID)
        XCTAssertEqual(try titles(owner), ["Ready bulk-1", "Ready bulk-2", "Draft bulk-3"])

        launcher.stop()  // shutdown, then a restart with the same data folder: the owner is still enrolled and needs no code
        try launcher.start(dataDir: dataDir, socket: socket)
        let again = CoreClient(socketPath: socket, signer: signer, clientID: "owner-swift-ci-0001")
        XCTAssertEqual((try again.consent()["grants"] as? [Any])?.count, 0)
        XCTAssertEqual(try again.briefingSchedule().schedule, schedule)
        XCTAssertNil(try again.setBriefingSchedule(nil).schedule)
        let watcher = try XCTUnwrap(again.sourceWatchers().first { $0.id == "documents" })
        XCTAssertEqual(watcher.state, .stopped)
        XCTAssertEqual(watcher.cadenceMinutes, 23)
        XCTAssertEqual(watcher.dailyBudget, 5)
        XCTAssertEqual(try again.bulkUndo(bulkID: bulkID)["status"] as? String, "done")
        XCTAssertEqual(try titles(again), before)
        XCTAssertThrowsError(try intruder.enrolSelf(bootstrapCode: launcher.bootstrapCode), "even the new code cannot create a second owner")
    }

    // MARK: lifecycle

    private func python() throws -> String {
        let environment = ProcessInfo.processInfo.environment
        if environment["CI"] != nil { XCTAssertNotNil(environment["ATLAS_CI_PYTHON"], "on CI this test must run, not be skipped") }
        return try XCTUnwrap(environment["ATLAS_CI_PYTHON"], "ATLAS_CI_PYTHON is not set")
    }

    private func workspace() throws -> (base: URL, dataDir: String, socket: String) {
        let base = URL(fileURLWithPath: "/tmp/atl" + UUID().uuidString.prefix(8).lowercased())
        try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        return (base, base.appendingPathComponent("core").path, base.appendingPathComponent("run/core.sock").path)
    }

    private func alive(_ pid: Int32) -> Bool { kill(pid, 0) == 0 }

    func testStopTerminatesWaitsForAndReapsTheCoreAndStartIsIdempotent() throws {
        guard ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] != nil || ProcessInfo.processInfo.environment["CI"] != nil else { throw XCTSkip("ATLAS_CI_PYTHON is not set") }
        let py = try python(), w = try workspace()
        try CoreTestKeychain.verifyEmpty(python: py)
        let launcher = CoreLauncher(executable: URL(fileURLWithPath: py), arguments: ["-m", "atlas_core.serve"])
        defer { launcher.stop(); CoreTestKeychain.clean(python: py); try? FileManager.default.removeItem(at: w.base) }
        try launcher.start(dataDir: w.dataDir, socket: w.socket)
        let pid = try XCTUnwrap(launcher.processID)
        try launcher.start(dataDir: w.dataDir, socket: w.socket)  // a second start while running must not start a second Core
        XCTAssertEqual(launcher.processID, pid)
        launcher.stop()
        XCTAssertFalse(launcher.isRunning)
        XCTAssertFalse(alive(pid), "stop must leave no process behind")
    }

    func testARelaunchedAppReapsTheCoreItsPredecessorLeftBehindAndStartsOneCleanCore() throws {
        guard ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] != nil || ProcessInfo.processInfo.environment["CI"] != nil else { throw XCTSkip("ATLAS_CI_PYTHON is not set") }
        let py = try python(), w = try workspace()
        try CoreTestKeychain.verifyEmpty(python: py)
        let first = CoreLauncher(executable: URL(fileURLWithPath: py), arguments: ["-m", "atlas_core.serve"])
        let second = CoreLauncher(executable: URL(fileURLWithPath: py), arguments: ["-m", "atlas_core.serve"])
        defer { first.stop(); second.stop(); CoreTestKeychain.clean(python: py); try? FileManager.default.removeItem(at: w.base) }
        do { try first.start(dataDir: w.dataDir, socket: w.socket) } catch { XCTFail("first.start threw: \(error)"); throw error }
        let oldPid = try XCTUnwrap(first.processID)
        // The app "crashed" without stopping its Core: a new app instance (a new launcher object) starts against the same folder and socket.
        do { try second.start(dataDir: w.dataDir, socket: w.socket) } catch { XCTFail("second.start threw: \(error)"); throw error }
        let newPid = try XCTUnwrap(second.processID)
        XCTAssertNotEqual(oldPid, newPid)
        XCTAssertFalse(alive(oldPid) && first.isRunning, "the Core left behind must have been stopped")
        let signer = Curve25519.Signing.PrivateKey()
        let owner = CoreClient(socketPath: w.socket, signer: signer, clientID: "owner-swift-ci-0002")
        do { try owner.enrolSelf(bootstrapCode: second.bootstrapCode) } catch { XCTFail("enrolSelf threw: \(error)"); throw error }
        //  // the one Core on that socket is the new one and answers
        XCTAssertEqual((try owner.consent()["grants"] as? [Any])?.count, 0)
    }

    func testAStaleSocketAndAStalePidFileDoNotPreventStartingAndAnUnrelatedPidIsNeverKilled() throws {
        guard ProcessInfo.processInfo.environment["ATLAS_CI_PYTHON"] != nil || ProcessInfo.processInfo.environment["CI"] != nil else { throw XCTSkip("ATLAS_CI_PYTHON is not set") }
        let py = try python(), w = try workspace()
        try CoreTestKeychain.verifyEmpty(python: py)
        try FileManager.default.createDirectory(atPath: (w.socket as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        let staleSocket = try listen(on: w.socket)
        close(staleSocket)  // a real socket node with no listener, not an ordinary file
        let unrelated = Process()  // an unrelated process whose pid is written in the pid file: it must survive
        unrelated.executableURL = URL(fileURLWithPath: "/bin/sleep")
        unrelated.arguments = ["30"]
        try unrelated.run()
        try String(unrelated.processIdentifier).write(toFile: (w.socket as NSString).deletingLastPathComponent + "/core.pid", atomically: true, encoding: .utf8)
        let launcher = CoreLauncher(executable: URL(fileURLWithPath: py), arguments: ["-m", "atlas_core.serve"])
        defer { launcher.stop(); unrelated.terminate(); unrelated.waitUntilExit(); CoreTestKeychain.clean(python: py); try? FileManager.default.removeItem(at: w.base) }
        try launcher.start(dataDir: w.dataDir, socket: w.socket)
        XCTAssertTrue(launcher.isRunning)
        XCTAssertTrue(unrelated.isRunning, "a pid that is not this Core must never be terminated")
    }

    /// A listener that really answers on the socket path (bound and listening, in this process).
    private func listen(on path: String) throws -> Int32 {
        let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        XCTAssertGreaterThanOrEqual(fd, 0)
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let bytes = Array(path.utf8CString)
        withUnsafeMutableBytes(of: &address.sun_path) { buffer in for (i, byte) in bytes.enumerated() { buffer[i] = UInt8(bitPattern: byte) } }
        let length = socklen_t(MemoryLayout<sockaddr_un>.size)
        let bound = withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, length) } }
        XCTAssertEqual(bound, 0)
        XCTAssertEqual(Darwin.listen(fd, 16), 0)
        return fd
    }

    func testALiveListenerIsNeverUnlinkedWhateverThePidFileSaysAndStartingFailsSafely() throws {
        let w = try workspace()
        try FileManager.default.createDirectory(atPath: (w.socket as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: w.base) }
        let pidFile = (w.socket as NSString).deletingLastPathComponent + "/core.pid"
        let unrelated = Process()  // a live process that is NOT this Core
        unrelated.executableURL = URL(fileURLWithPath: "/bin/sleep")
        unrelated.arguments = ["30"]
        try unrelated.run()
        defer { unrelated.terminate(); unrelated.waitUntilExit() }
        let cases: [(String, String?)] = [("absent", nil), ("malformed", "not-a-pid"), ("stale", "999999"), ("unmatched", String(unrelated.processIdentifier))]
        for (name, content) in cases {
            try? FileManager.default.removeItem(atPath: w.socket)
            try? FileManager.default.removeItem(atPath: pidFile)
            if let content = content { try content.write(toFile: pidFile, atomically: true, encoding: .utf8) }
            let listener = try listen(on: w.socket)
            defer { close(listener) }
            let launcher = CoreLauncher(executable: URL(fileURLWithPath: "/usr/bin/false"), arguments: [])
            XCTAssertThrowsError(try launcher.start(dataDir: w.dataDir, socket: w.socket), "pid file \(name)")
            XCTAssertTrue(FileManager.default.fileExists(atPath: w.socket), "the live socket must still exist (pid file \(name))")
            XCTAssertTrue(CoreLauncher.isAnswering(socket: w.socket), "the listener must still answer (pid file \(name))")
            XCTAssertTrue(unrelated.isRunning, "an unrelated process is never terminated (pid file \(name))")
            XCTAssertFalse(launcher.isRunning)
        }
    }

    func testOrdinaryFileAndSymlinkAtSocketPathArePreservedWithoutStartingCore() throws {
        let w = try workspace()
        try FileManager.default.createDirectory(atPath: (w.socket as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: w.base) }
        let bytes = Data("private owner data".utf8)
        let atSocket = URL(fileURLWithPath: w.socket)
        let target = w.base.appendingPathComponent("unrelated")
        let launcher = CoreLauncher(executable: URL(fileURLWithPath: "/usr/bin/false"), arguments: [])
        try bytes.write(to: atSocket)
        XCTAssertThrowsError(try launcher.start(dataDir: w.dataDir, socket: w.socket))
        XCTAssertEqual(try Data(contentsOf: atSocket), bytes)
        try FileManager.default.removeItem(at: atSocket)
        try bytes.write(to: target)
        try FileManager.default.createSymbolicLink(at: atSocket, withDestinationURL: target)
        XCTAssertThrowsError(try launcher.start(dataDir: w.dataDir, socket: w.socket))
        XCTAssertEqual(try FileManager.default.destinationOfSymbolicLink(atPath: atSocket.path), target.path)
        XCTAssertEqual(try Data(contentsOf: target), bytes)
        XCTAssertFalse(launcher.isRunning)
    }

    func testSwiftLauncherLeavesAnUnansweredSocketForCoreToInspectAndReplace() throws {
        let w = try workspace()
        try FileManager.default.createDirectory(atPath: (w.socket as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: w.base) }
        let listener = try listen(on: w.socket)
        close(listener)
        XCTAssertFalse(CoreLauncher.isAnswering(socket: w.socket))
        let launcher = CoreLauncher(executable: URL(fileURLWithPath: "/usr/bin/false"), arguments: [])
        try launcher.reapLeftovers(socket: w.socket, dataDir: w.dataDir)
        XCTAssertTrue(FileManager.default.fileExists(atPath: w.socket))
    }

    func testACoreThatExitsBecauseTheKeychainIsLockedIsReportedAsNeedingOwnerSignIn() throws {
        let w = try workspace()
        defer { try? FileManager.default.removeItem(at: w.base) }
        let script = w.base.appendingPathComponent("locked.sh")  // stands in for a Core that exits with the needs-sign-in status
        try "#!/bin/sh\nexit 6\n".write(to: script, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: script.path)
        let launcher = CoreLauncher(executable: script, arguments: [])
        XCTAssertThrowsError(try launcher.start(dataDir: w.dataDir, socket: w.socket, timeoutSeconds: 10)) { error in
            XCTAssertTrue("\(error)".contains("Mac needs owner sign-in"), "\(error)")
        }
        XCTAssertFalse(launcher.isRunning)
    }
}
