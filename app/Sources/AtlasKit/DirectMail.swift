import Foundation

public enum DirectMailProvider: String, CaseIterable, Identifiable, Sendable {
    case gmail, outlook

    public var id: String { rawValue }
    public var title: String { self == .gmail ? "Gmail" : "Outlook" }

    /// The signed owner socket can return only the named provider's sign-in page, not an arbitrary browser destination.
    public func authorizationURL(_ value: String) -> URL? {
        guard value.utf8.count <= 2_048, let parts = URLComponents(string: value),
              parts.scheme == "https", parts.port == nil, parts.user == nil, parts.password == nil, parts.fragment == nil,
              parts.host == (self == .gmail ? "accounts.google.com" : "login.microsoftonline.com"),
              parts.percentEncodedPath == (self == .gmail ? "/o/oauth2/v2/auth" : "/common/oauth2/v2.0/authorize"),
              let items = parts.queryItems else { return nil }
        let callbacks = items.filter { $0.name == "redirect_uri" }
        guard callbacks.count == 1, let callback = callbacks.first?.value,
              let local = URLComponents(string: callback), local.scheme == "http", local.host == "127.0.0.1",
              let port = local.port, (1024...65535).contains(port), local.path == "/atlas/mail/callback",
              local.user == nil, local.password == nil, local.fragment == nil, local.query == nil else { return nil }
        return parts.url
    }
}

public enum DirectMailStatus: String, Decodable, Sendable {
    case unavailable, notConfigured = "not_configured", notConnected = "not_connected", waiting, connected
}

public struct DirectMailMatches: Decodable, Sendable {
    public let ticket: String
    public let count: Int
    public let partial: Bool
}

public struct DirectMailOriginal: Decodable, Sendable {
    public let text: String
    public let originalSHA: String
    public let subject: String?
    public let attachmentOnly: Bool?

    enum CodingKeys: String, CodingKey {
        case text, subject
        case attachmentOnly = "attachment_only"
        case originalSHA = "original_sha256"
    }
}

public struct DirectMailAttachmentResult: Decodable, Sendable {
    public struct Choice: Decodable, Identifiable, Sendable {
        public let part: String
        public let name: String
        public var id: String { part }
    }

    public let status: String
    public let originalSHA: String
    public let choices: [Choice]?
    public let blocked: Int?
    public let part: String?
    public let name: String?
    public let text: String?
    public let partial: Bool?
    public let scanPages: [Int]?
    public let imageScan: Bool?
    public let scanPage: Int?
    public let format: String?
    public let payloadDigest: String?
    public let scanBytes: String?

    private enum CodingKeys: String, CodingKey {
        case status, choices, blocked, part, name, text, partial
        case originalSHA = "original_sha256"
        case scanPages = "scan_pages"
        case imageScan = "image_scan"
        case scanPage = "scan_page"
        case format
        case payloadDigest = "payload_digest"
        case scanBytes = "scan_bytes"
    }
}

public struct DirectMailEvidence: Decodable, Sendable {
    public let status: String
    public let quotes: [String]
    public let originalSHA: String

    enum CodingKeys: String, CodingKey {
        case status, quotes
        case originalSHA = "original_sha256"
    }
}

public struct DirectMailPairedEvidence: Decodable, Sendable {
    public let status: String
    public let documentQuotes: [String]
    public let mailQuotes: [String]
    public let documentSHA: String
    public let mailSHA: String

    enum CodingKeys: String, CodingKey {
        case status
        case documentQuotes = "document_quotes"
        case mailQuotes = "mail_quotes"
        case documentSHA = "document_sha256"
        case mailSHA = "mail_sha256"
    }
}

public enum DirectMailIntent {
    /// An explicit Ask request just opens a private draft. It never picks an account or runs a search.
    public static func phrase(from question: String) -> String? {
        let cleaned = question.trimmingCharacters(in: .whitespacesAndNewlines)
        let prefixes = ["search connected mail for ", "search my connected mail for ", "find in connected mail: "]
        guard let prefix = prefixes.first(where: { cleaned.lowercased().hasPrefix($0) }) else { return nil }
        let phrase = cleaned.dropFirst(prefix.count).trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...160).contains(phrase.utf8.count),
              !phrase.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
              !phrase.contains("\""), !phrase.contains("\\") else { return nil }
        return phrase
    }
}
