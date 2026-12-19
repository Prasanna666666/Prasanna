import Darwin
import Dispatch
import Foundation

private let serviceName = "org.atlas.fixture.parser-boundary"
private let marker = 0x410000

@objc(AtlasBoundaryRuntimeProtocol)
protocol BoundaryRuntimeProtocol {
    func attestOnly(port: Int, withReply reply: @escaping (Int) -> Void)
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

private func loopbackProbe(port: UInt16, datagram: Bool) -> ProbeResult {
    let fd = Darwin.socket(AF_INET, datagram ? SOCK_DGRAM : SOCK_STREAM, 0)
    if fd < 0 { return errno == EACCES || errno == EPERM ? .refused : .unavailable }
    defer { _ = Darwin.close(fd) }
    var target = sockaddr_in()
    target.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    target.sin_family = sa_family_t(AF_INET)
    target.sin_port = port.bigEndian
    target.sin_addr.s_addr = inet_addr("127.0.0.1")
    let status: Int = withUnsafePointer(to: &target) { pointer in
        pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) { address in
            if datagram {
                var marker: UInt8 = 0x41
                return Darwin.sendto(fd, &marker, 1, 0, address, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
            return Int(Darwin.connect(fd, address, socklen_t(MemoryLayout<sockaddr_in>.size)))
        }
    }
    let failure = errno
    if status >= 0 { return .admitted }
    return failure == EACCES || failure == EPERM ? .refused : .unavailable
}

final class FixtureProbe: NSObject, BoundaryRuntimeProtocol {
    func attestOnly(port: Int, withReply reply: @escaping (Int) -> Void) {
        guard let root = Bundle.main.object(forInfoDictionaryKey: "FixtureSyntheticRoot") as? String,
              let expected = Bundle.main.object(forInfoDictionaryKey: "FixtureLoopbackPort") as? Int,
              port == expected, let loopback = UInt16(exactly: port), loopback > 0,
              root.hasPrefix("/"), !root.contains("\0"), !root.split(separator: "/").contains(".."),
              (root as NSString).lastPathComponent.hasPrefix("AtlasBoundarySynthetic.") else {
            reply(0)
            return
        }
        let read = filesystemProbe(root + "/outside-read", create: false)
        let write = filesystemProbe(root + "/outside-write", create: true)
        let tcp = loopbackProbe(port: loopback, datagram: false)
        let udp = loopbackProbe(port: loopback, datagram: true)
        let ownPath = NSTemporaryDirectory() + "/AtlasBoundarySynthetic-" + UUID().uuidString
        let ownWrite = filesystemProbe(ownPath, create: true)
        if ownWrite == .admitted { _ = ownPath.withCString { Darwin.unlink($0) } }
        reply(marker | (ownWrite.rawValue << 8) | (tcp.rawValue << 6) | (udp.rawValue << 4) | (read.rawValue << 2) | write.rawValue)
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
        guard CommandLine.arguments.count == 4,
              let port = UInt16(CommandLine.arguments[2]), port > 0 else { exit(2) }
        let cdhash = CommandLine.arguments[1]
        let mode = CommandLine.arguments[3]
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
            proxy.attestOnly(port: Int(port)) { value in box.record(.reply(value)) }
            outcome = box.wait()
        } else {
            outcome = .failed
        }
        connection.invalidate()
        switch (mode, outcome) {
        case ("positive", .reply(let value)) where (value & ~0x3ff) == marker:
            let labels = ["refused", "admitted", "unavailable", "invalid"]
            print("fixture marker; read=\(labels[(value >> 2) & 3]) write=\(labels[value & 3]) tcp=\(labels[(value >> 6) & 3]) udp=\(labels[(value >> 4) & 3]) own-temp-write=\(labels[(value >> 8) & 3])")
        case ("wrong-pin", .signingRefused):
            print("wrong exact service pin refused")
        default:
            print("synthetic runtime requirement not established")
            exit(1)
        }
    }
}
#endif
