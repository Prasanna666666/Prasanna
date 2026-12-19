#if os(macOS)
import Darwin
import Foundation
import Security

@objc(AtlasDocumentReaderProtocol)
protocol AtlasDocumentReaderProtocol {
    func bindPrivateReader(_ input: FileHandle, output: FileHandle, withReply reply: @escaping (Bool) -> Void)
}

@available(macOS 15.0, *)
private struct ReleaseConfiguration {
    let parentRequirement: String
    let workerRequirement: String
    let worker: URL

    init?(_ bundle: Bundle) {
        guard bundle.bundleIdentifier == "invalid.atlas.document-reader",
              bundle.object(forInfoDictionaryKey: "AtlasDocumentReaderQualified") as? Bool == true,
              let team = bundle.object(forInfoDictionaryKey: "AtlasReaderTeamID") as? String,
              team.utf8.count == 10,
              team.utf8.allSatisfy({ (48...57).contains($0) || (65...90).contains($0) }),
              let pin = bundle.object(forInfoDictionaryKey: "AtlasReaderWorkerCDHash") as? String,
              pin.utf8.count == 40,
              pin.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else { return nil }
        parentRequirement = """
        anchor apple generic and identifier "invalid.atlas.app" and certificate leaf[subject.OU] = "\(team)"
        """
        workerRequirement = "cdhash H\"\(pin)\""
        worker = bundle.bundleURL.appendingPathComponent("Contents/Helpers/AtlasReaderWorker").standardizedFileURL
    }

    /// The launch path comes only from the fixed layout of the signed service.
    func workerMatchesPin() -> Bool {
        guard worker.resolvingSymlinksInPath().path == worker.path,
              FileManager.default.isExecutableFile(atPath: worker.path) else { return false }
        let flags = SecCSFlags()
        var requirement: SecRequirement?
        var code: SecStaticCode?
        guard SecRequirementCreateWithString(workerRequirement as CFString, flags, &requirement) == errSecSuccess,
              let requirement,
              SecStaticCodeCreateWithPath(worker as CFURL, flags, &code) == errSecSuccess,
              let code else { return false }
        return SecStaticCodeCheckValidity(code, flags, requirement) == errSecSuccess
    }
}

@available(macOS 15.0, *)
private final class ReaderSession: NSObject, AtlasDocumentReaderProtocol, @unchecked Sendable {
    private let queue = DispatchQueue(label: "invalid.atlas.document-reader.service")
    private let configuration: ReleaseConfiguration
    private var used = false
    private var worker: Process?

    init(configuration: ReleaseConfiguration) { self.configuration = configuration }

    private func pipeInfo(_ handle: FileHandle, access: Int32) -> stat? {
        var info = stat()
        let fd = handle.fileDescriptor
        let flags = fcntl(fd, F_GETFL)
        guard fd >= 0, flags >= 0, flags & O_ACCMODE == access,
              fstat(fd, &info) == 0, info.st_mode & mode_t(S_IFMT) == mode_t(S_IFIFO) else { return nil }
        return info
    }

    func bindPrivateReader(_ input: FileHandle, output: FileHandle, withReply reply: @escaping (Bool) -> Void) {
        queue.async {
            defer { try? input.close(); try? output.close() }
            guard !self.used else { reply(false); return }
            self.used = true
            guard let inbound = self.pipeInfo(input, access: O_RDONLY),
                  let outbound = self.pipeInfo(output, access: O_WRONLY),
                  inbound.st_dev != outbound.st_dev || inbound.st_ino != outbound.st_ino,
                  self.configuration.workerMatchesPin() else { reply(false); return }
            let process = Process()
            process.executableURL = self.configuration.worker
            process.arguments = []
            // Keep the installed service's container temp separate from the
            // worker's confstr TMPDIR; confinement must deny writes to both.
            let serviceTemp = FileManager.default.temporaryDirectory.resolvingSymlinksInPath().path
            guard serviceTemp.hasPrefix("/"), serviceTemp != "/" else { reply(false); return }
            process.environment = ["ATLAS_READER_SERVICE_TEMP": serviceTemp]
            process.currentDirectoryURL = URL(fileURLWithPath: "/", isDirectory: true)
            process.standardInput = input
            process.standardOutput = output
            process.standardError = FileHandle.nullDevice
            do {
                try process.run()
                self.worker = process
                // The worker, not this bind acknowledgement, emits the ready marker.
                reply(true)
                self.queue.asyncAfter(deadline: .now() + 10) { self.stop() }
            } catch {
                reply(false)
            }
        }
    }

    func invalidate() { queue.async { self.stop() } }

    private func stop() {
        if let worker, worker.isRunning { worker.terminate() }
        worker = nil
    }
}

@available(macOS 15.0, *)
private final class ReaderListener: NSObject, NSXPCListenerDelegate {
    private let configuration: ReleaseConfiguration
    init(configuration: ReleaseConfiguration) { self.configuration = configuration }

    func listener(_ listener: NSXPCListener, shouldAcceptNewConnection connection: NSXPCConnection) -> Bool {
        let session = ReaderSession(configuration: configuration)
        connection.setCodeSigningRequirement(configuration.parentRequirement)
        connection.exportedInterface = NSXPCInterface(with: AtlasDocumentReaderProtocol.self)
        connection.exportedObject = session
        connection.interruptionHandler = { session.invalidate() }
        connection.invalidationHandler = { session.invalidate() }
        connection.resume()
        return true
    }
}

if #available(macOS 15.0, *), let configuration = ReleaseConfiguration(.main) {
    let delegate = ReaderListener(configuration: configuration)
    let listener = NSXPCListener.service()
    listener.delegate = delegate
    withExtendedLifetime(delegate) {
        listener.resume()
        RunLoop.current.run()
    }
}
exit(2)
#endif
