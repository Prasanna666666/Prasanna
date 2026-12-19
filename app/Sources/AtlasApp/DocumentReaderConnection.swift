#if os(macOS)
import Foundation

/// XPC carries anonymous pipe endpoints, never document bytes or user paths.
@objc(AtlasDocumentReaderProtocol)
protocol AtlasDocumentReaderProtocol {
    func bindPrivateReader(_ input: FileHandle, output: FileHandle, withReply reply: @escaping (Bool) -> Void)
}

@available(macOS 15.0, *)
enum DocumentReaderConnection {
    private static let serviceName = "invalid.atlas.document-reader"

    /// Only the signed release configuration may supply the hash of the independently
    /// qualified helper. A process using the service name alone is not trusted.
    static func requirement(forQualifiedCDHash cdhash: String) -> String? {
        guard cdhash.utf8.count == 40,
              cdhash.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else { return nil }
        return "cdhash H\"\(cdhash)\""
    }

    /// The caller must wait for the qualified worker's ready frame and enforce time
    /// and byte limits on these pipes. A successful XPC bind is not worker readiness.
    static func connect(qualifiedCDHash: String, completion: @escaping @Sendable (Channel?) -> Void) {
        guard let requirement = requirement(forQualifiedCDHash: qualifiedCDHash) else {
            completion(nil)
            return
        }
        let connection = NSXPCConnection(serviceName: serviceName)
        connection.remoteObjectInterface = NSXPCInterface(with: AtlasDocumentReaderProtocol.self)
        connection.setCodeSigningRequirement(requirement)
        Binding(connection: connection, completion: completion).start()
    }

    final class Channel: @unchecked Sendable {
        let request: FileHandle
        let result: FileHandle
        private let connection: NSXPCConnection
        private let lock = NSLock()
        private var closed = false

        fileprivate init(request: FileHandle, result: FileHandle, connection: NSXPCConnection) {
            self.request = request
            self.result = result
            self.connection = connection
        }

        func close() {
            lock.lock()
            guard !closed else { lock.unlock(); return }
            closed = true
            lock.unlock()
            connection.invalidate()
            try? request.close()
            try? result.close()
        }

        deinit { close() }
    }

    private final class Binding: @unchecked Sendable {
        // Queue serializes timeouts with reply, interruption, or invalidation.
        private let queue = DispatchQueue(label: "invalid.atlas.document-reader.bind")
        private let connection: NSXPCConnection
        private let completion: @Sendable (Channel?) -> Void
        private let requests = Pipe()
        private let results = Pipe()
        private var finished = false
        private weak var handedOff: Channel?

        init(connection: NSXPCConnection, completion: @escaping @Sendable (Channel?) -> Void) {
            self.connection = connection
            self.completion = completion
        }

        func start() {
            queue.async {
                self.connection.invalidationHandler = { [weak self] in self?.connectionLost() }
                self.connection.interruptionHandler = { [weak self] in self?.connectionLost() }
                self.connection.resume()
                self.queue.asyncAfter(deadline: .now() + 5) { self.settle(false) }
                guard let peer = self.connection.remoteObjectProxyWithErrorHandler({ [weak self] _ in self?.finish(false) })
                      as? AtlasDocumentReaderProtocol else { self.settle(false); return }
                peer.bindPrivateReader(self.requests.fileHandleForReading, output: self.results.fileHandleForWriting) { accepted in
                    self.finish(accepted)
                }
            }
        }

        private func finish(_ accepted: Bool) { queue.async { self.settle(accepted) } }

        private func connectionLost() {
            queue.async {
                if let channel = self.handedOff { channel.close() }
                else { self.settle(false) }
            }
        }

        private func settle(_ accepted: Bool) {
            guard !finished else { return }
            finished = true
            try? requests.fileHandleForReading.close()
            try? results.fileHandleForWriting.close()
            if accepted {
                let channel = Channel(request: requests.fileHandleForWriting, result: results.fileHandleForReading, connection: connection)
                handedOff = channel
                connection.invalidationHandler = { [weak channel] in channel?.close() }
                connection.interruptionHandler = { [weak channel] in channel?.close() }
                completion(channel)
            } else {
                connection.invalidate()
                try? requests.fileHandleForWriting.close()
                try? results.fileHandleForReading.close()
                completion(nil)
            }
        }
    }
}
#endif
