import Foundation

/// How a signed request reaches a Core. The contract, the signing and every rule are the same whichever way it travels.
public protocol HTTPTransport {
    func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response
}

extension UnixHTTP: HTTPTransport {}

/// The remote channel for a phone: HTTPS to the address in the pairing invite (a private network such as a VPN, or a relay the owner runs in front of the Mac; the channel itself is the owner's choice, G-O14).
/// Plain HTTP is limited to a literal private or loopback IPv4 address on an owner-selected protected network. Requests cannot change origins.
public struct RemoteHTTP: HTTPTransport {
    public let base: URL
    public var timeout: TimeInterval = 20
    private static let maxReply = 4_000_000
    private static let maxRequest = 64 * 1024

    public init?(address: String) {
        guard let parts = URLComponents(string: address), let url = parts.url,
              let scheme = parts.scheme?.lowercased(), let host = parts.host, !host.isEmpty,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/", parts.port.map({ (1...65_535).contains($0) }) ?? true
        else { return nil }
        let octets = host.split(separator: ".", omittingEmptySubsequences: false)
        let literalIPv4 = octets.count == 4 && octets.allSatisfy { segment in
            guard let value = UInt8(segment) else { return false }
            return String(value) == segment
        }
        guard scheme == "https" || (scheme == "http" && literalIPv4 && ConnectDraft.isHomeNetwork(host)) else { return nil }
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
        init(limit: Int) { self.limit = limit }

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

    public func send(method: String, target: String, headers: [String: String], body: Data) throws -> UnixHTTP.Response {
        guard ["GET", "POST"].contains(method), body.count <= Self.maxRequest, timeout.isFinite, timeout > 0,
              let url = boundTarget(target) else { throw AtlasError.local("address") }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = method
        request.httpShouldHandleCookies = false
        for (key, value) in headers { request.setValue(value, forHTTPHeaderField: key) }
        if !body.isEmpty { request.httpBody = body }
        let collector = Collector(limit: Self.maxReply)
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
        return UnixHTTP.Response(status: http.statusCode, headers: headers, body: data)
    }
}
