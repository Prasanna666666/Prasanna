import CryptoKit
import Darwin
import Foundation

public struct WireResponse {
    public let status: Int
    public let headers: [String: String]
    public let body: Data
    public init(status: Int, headers: [String: String], body: Data) { self.status = status; self.headers = headers; self.body = body }
}

/// How a signed request reaches a Core. The contract, the signing and every rule are the same whichever way it travels.
public protocol HTTPTransport {
    func send(method: String, target: String, headers: [String: String], body: Data) throws -> WireResponse
}

/// The addresses over which plain HTTP is accepted: this machine, a home network, or an encrypted private network (VPN). Everything else needs HTTPS.
public func isPrivateNetworkAddress(_ host: String) -> Bool {
    let octets = host.split(separator: ".", omittingEmptySubsequences: false)
    guard octets.count == 4, octets.allSatisfy({ part in UInt8(part).map { String($0) == part } ?? false }) else { return false }
    let p = octets.compactMap { Int($0) }
    return p[0] == 127 || p[0] == 10 || (p[0] == 192 && p[1] == 168) || (p[0] == 172 && (16...31).contains(p[1]))
        || (p[0] == 169 && p[1] == 254) || (p[0] == 100 && (64...127).contains(p[1]))
}

/// HTTP/1.1 over the Core's owner-only Unix socket, for the Mac that hosts the Core. One request per connection.
public struct UnixHTTP: HTTPTransport {
    public let path: String
    public init(path: String) { self.path = path }

    /// A reply is never read past this many bytes (the Core's own contract limit is far below it), and the read and write deadlines stay bounded.
    static let maxReply = 8_000_000
    static let ioTimeout = 30

    public func send(method: String, target: String, headers: [String: String], body: Data) throws -> WireResponse {
        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw AtlasError.local("socket") }
        defer { close(fd) }
        var noSignal: Int32 = 1  // a peer that closes mid-write is an error to report, never a SIGPIPE that ends the app
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout<Int32>.size))
        var readLimit = timeval(tv_sec: Self.ioTimeout, tv_usec: 0)
        var writeLimit = timeval(tv_sec: Self.ioTimeout, tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &readLimit, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &writeLimit, socklen_t(MemoryLayout<timeval>.size))
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let capacity = MemoryLayout.size(ofValue: address.sun_path)
        let bytes = path.utf8CString.map { UInt8(bitPattern: $0) }  // includes the terminating NUL
        guard bytes.count <= capacity else { throw AtlasError.local("path too long") }
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: bytes) }
        let connected = withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
        guard connected == 0 else { throw AtlasError.local("connect") }
        var head = "\(method) \(target) HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nContent-Length: \(body.count)\r\n"
        for (key, value) in headers { head += "\(key): \(value)\r\n" }
        var request = Data((head + "\r\n").utf8)
        request.append(body)
        try request.withUnsafeBytes { raw in
            var sent = 0
            while sent < raw.count {
                let n = write(fd, raw.baseAddress!.advanced(by: sent), raw.count - sent)
                guard n > 0 else { throw AtlasError.local("write") }
                sent += n
            }
        }
        var received = Data()
        var buffer = [UInt8](repeating: 0, count: 65536)
        while true {
            let n = read(fd, &buffer, buffer.count)
            if n < 0 { throw AtlasError.local("read") }
            if n == 0 { break }
            received.append(buffer, count: n)
            if received.count > Self.maxReply { throw AtlasError.local("response too large") }
        }
        return try Self.parse(received)
    }

    static func parse(_ data: Data) throws -> WireResponse {
        guard let split = data.range(of: Data("\r\n\r\n".utf8)), let head = String(data: data[..<split.lowerBound], encoding: .utf8) else { throw AtlasError.local("response") }
        let lines = head.components(separatedBy: "\r\n")
        let parts = lines[0].split(separator: " ")
        guard parts.count >= 2, let status = Int(parts[1]) else { throw AtlasError.local("status") }
        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            if let colon = line.firstIndex(of: ":") { headers[line[..<colon].lowercased()] = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces) }
        }
        return WireResponse(status: status, headers: headers, body: data[split.upperBound...])
    }
}

/// The remote channel for a phone: HTTPS to the address in the pairing invite (a private network such as a VPN, or a relay the owner runs in front of the Mac; the channel itself is the owner's choice, G-O14).
/// Plain HTTP is limited to a literal private or loopback IPv4 address on an owner-selected protected network. Requests cannot change origins.
public struct RemoteHTTP: HTTPTransport {
    public let base: URL
    public var timeout: TimeInterval = 20
    private static let maxReply = 4_000_000
    private static let maxRequest = 64 * 1024
    /// When set, the server must present exactly this certificate (Atlas's own relay certificate, pinned from the invite).
    private let certificate: String?

    public init?(address: String, certificate: String? = nil) {
        self.certificate = certificate
        guard let parts = URLComponents(string: address), let url = parts.url,
              let scheme = parts.scheme?.lowercased(), let host = parts.host, !host.isEmpty,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/", parts.port.map({ (1...65_535).contains($0) }) ?? true
        else { return nil }
        guard scheme == "https" || (scheme == "http" && isPrivateNetworkAddress(host)) else { return nil }
        base = url
    }

    /// Collects the reply as it arrives and ends the transfer the moment it passes the cap, so an oversized or endless reply is never buffered whole. Redirects are never followed.
    private final class Collector: NSObject, URLSessionDataDelegate {
        let limit: Int
        let finished = DispatchSemaphore(value: 0)
        var body = Data()
        var response: HTTPURLResponse?
        var failure: Error?
        var tooLarge = false
        let certificate: String?
        init(limit: Int, certificate: String?) { self.limit = limit; self.certificate = certificate }

        func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge, completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
            guard let certificate, challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust else {
                completionHandler(.performDefaultHandling, nil)
                return
            }
            guard let trust = challenge.protectionSpace.serverTrust, let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate], let leaf = chain.first,
                  SHA256.hash(data: SecCertificateCopyData(leaf) as Data).map({ String(format: "%02x", $0) }).joined() == certificate
            else {
                completionHandler(.cancelAuthenticationChallenge, nil)
                return
            }
            completionHandler(.useCredential, URLCredential(trust: trust))
        }

        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }

        func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse, completionHandler: @escaping (URLSession.ResponseDisposition) -> Void) {
            self.response = response as? HTTPURLResponse
            if response.expectedContentLength > Int64(limit) {
                tooLarge = true
                completionHandler(.cancel)
            } else {
                completionHandler(.allow)
            }
        }

        func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
            guard data.count <= limit - body.count else {
                tooLarge = true
                dataTask.cancel()
                return
            }
            body.append(data)
        }

        func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
            failure = error
            finished.signal()
        }
    }

    func boundTarget(_ target: String) -> URL? {
        guard target.hasPrefix("/v1/"), !target.contains("\\"),
              !target.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
              let relative = URLComponents(string: target), relative.scheme == nil, relative.host == nil,
              relative.fragment == nil, !relative.path.split(separator: "/").contains(".."),
              let resolved = URL(string: target, relativeTo: base)?.absoluteURL,
              resolved.scheme?.lowercased() == base.scheme?.lowercased(),
              resolved.host?.lowercased() == base.host?.lowercased(), resolved.port == base.port
        else { return nil }
        return resolved
    }

    public func send(method: String, target: String, headers: [String: String], body: Data) throws -> WireResponse {
        guard ["GET", "POST"].contains(method), body.count <= Self.maxRequest, timeout.isFinite, timeout > 0,
              let url = boundTarget(target) else { throw AtlasError.local("address") }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = method
        request.httpShouldHandleCookies = false
        for (key, value) in headers { request.setValue(value, forHTTPHeaderField: key) }
        if !body.isEmpty { request.httpBody = body }
        let collector = Collector(limit: Self.maxReply, certificate: certificate)
        let configuration = URLSessionConfiguration.ephemeral
        let wait = min(60, max(1, timeout))
        configuration.timeoutIntervalForRequest = wait
        configuration.timeoutIntervalForResource = wait
        configuration.waitsForConnectivity = false
        configuration.connectionProxyDictionary = [
            "HTTPEnable": 0, "HTTPSEnable": 0, "SOCKSEnable": 0,
            "ProxyAutoConfigEnable": 0, "ProxyAutoDiscoveryEnable": 0,
        ]
        let session = URLSession(configuration: configuration, delegate: collector, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        session.dataTask(with: request).resume()
        guard collector.finished.wait(timeout: .now() + wait + 1) == .success else { throw AtlasError.local("reply_unverified") }
        guard !collector.tooLarge else { throw AtlasError.local("reply_too_large") }
        if let failure = collector.failure {
            guard collector.response == nil, let network = failure as? URLError,
                  [.notConnectedToInternet, .cannotFindHost, .cannotConnectToHost, .networkConnectionLost, .dnsLookupFailed, .timedOut].contains(network.code)
            else { throw AtlasError.local("reply_unverified") }
            throw AtlasError.local("unreachable")
        }
        guard let http = collector.response else { throw AtlasError.local("reply_unverified") }
        let data = collector.body
        var headers: [String: String] = [:]
        for (key, value) in http.allHeaderFields { if let k = key as? String, let v = value as? String { headers[k.lowercased()] = v } }
        return WireResponse(status: http.statusCode, headers: headers, body: data)
    }
}
