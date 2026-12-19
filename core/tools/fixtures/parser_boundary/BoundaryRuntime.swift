import Darwin
import Dispatch
import Foundation

private let serviceName = "org.atlas.fixture.parser-boundary"
private let marker = 0x4100

@objc(AtlasBoundaryRuntimeProtocol)
protocol BoundaryRuntimeProtocol {
    func attestOnly(withReply reply: @escaping (Int) -> Void)
}

#if FIXTURE_SERVICE
private enum ProbeResult: Int {
    case refused = 0, admitted = 1, unavailable = 2
}

private func filesystemProbe(_ path: String, create: Bool) -> ProbeResult {
    path.withCString { pointer in
        let descriptor = create
            ? Darwin.open(pointer, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, mode_t(0o600))
            : Darwin.open(pointer, O_RDONLY | O_NOFOLLOW)
        let failure = errno
        if descriptor >= 0 {
            _ = Darwin.close(descriptor)
            return .admitted
        }
        return failure == EACCES || failure == EPERM ? .refused : .unavailable
    }
}

final class FixtureProbe: NSObject, BoundaryRuntimeProtocol {
    func attestOnly(withReply reply: @escaping (Int) -> Void) {
        guard let root = Bundle.main.object(forInfoDictionaryKey: "FixtureSyntheticRoot") as? String,
              root.hasPrefix("/"), !root.contains("\0"), !root.split(separator: "/").contains(".."),
              (root as NSString).lastPathComponent.hasPrefix("AtlasBoundarySynthetic.") else {
            reply(0)
            return
        }
        let read = filesystemProbe(root + "/outside-read", create: false)
        let write = filesystemProbe(root + "/outside-write", create: true)
        reply(marker | (read.rawValue << 2) | write.rawValue)
    }
}

final class FixtureDelegate: NSObject, NSXPCListenerDelegate {
    func listener(_ listener: NSXPCListener,
                  shouldAcceptNewConnection connection: NSXPCConnection) -> Bool {
        // Private synthetic endpoint only. Inbound peer identity is not proven here.
        connection.exportedObject = FixtureProbe()
        connection.exportedInterface = NSXPCInterface(with: BoundaryRuntimeProtocol.self)
        connection.resume()
        return true
    }
}

@main
private enum FixtureMain {
    static func main() {
        let delegate = FixtureDelegate()
        let listener = NSXPCListener.service()
        listener.delegate = delegate
        withExtendedLifetime(delegate) {
            listener.resume()
            RunLoop.current.run()
        }
    }
}
#else
private enum Outcome {
    case reply(Int), signingRefused, failed
}

private final class ReplyBox {
    private let lock = NSLock()
    private let done = DispatchSemaphore(value: 0)
    private var outcome: Outcome?

    func record(_ answer: Outcome) {
        lock.lock()
        defer { lock.unlock() }
        guard outcome == nil else { return }
        outcome = answer
        done.signal()
    }

    func wait() -> Outcome {
        guard done.wait(timeout: .now() + 8) == .success else { return .failed }
        lock.lock()
        defer { lock.unlock() }
        return outcome ?? .failed
    }
}

@main
private enum FixtureMain {
    static func main() {
        guard CommandLine.arguments.count == 3 else { exit(2) }
        let cdhash = CommandLine.arguments[1]
        let mode = CommandLine.arguments[2]
        guard (mode == "positive" || mode == "wrong-pin"),
              cdhash.utf8.count == 40,
              cdhash.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else {
            exit(2)
        }
        let box = ReplyBox()
        let connection = NSXPCConnection(serviceName: serviceName)
        connection.remoteObjectInterface = NSXPCInterface(with: BoundaryRuntimeProtocol.self)
        connection.setCodeSigningRequirement("cdhash H\"\(cdhash)\"")
        connection.resume()
        let outcome: Outcome
        if let proxy = connection.remoteObjectProxyWithErrorHandler({ error in
            let e = error as NSError
            if e.domain == NSCocoaErrorDomain && e.code == NSXPCConnectionCodeSigningRequirementFailure {
                box.record(.signingRefused)
            } else {
                box.record(.failed)
            }
        }) as? BoundaryRuntimeProtocol {
            proxy.attestOnly { value in box.record(.reply(value)) }
            outcome = box.wait()
        } else {
            outcome = .failed
        }
        connection.invalidate()
        switch (mode, outcome) {
        case ("positive", .reply(let value)) where value == marker:
            print("fixture marker; two external filesystem operations refused")
        case ("positive", .reply(let value)) where (value & 0xff00) == marker:
            let labels = ["refused", "admitted", "unavailable", "invalid"]
            print("synthetic filesystem evidence insufficient: read=\(labels[(value >> 2) & 3]), write=\(labels[value & 3])")
            exit(1)
        case ("wrong-pin", .signingRefused):
            print("wrong exact service pin refused")
        default:
            print("synthetic runtime requirement not established")
            exit(1)
        }
    }
}
#endif
