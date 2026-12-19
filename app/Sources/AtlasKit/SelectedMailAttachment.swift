import CryptoKit
import Foundation

/// A verified Mail citation, not a filename or an instruction found in the cited message.
public struct SelectedMailAttachmentTarget: Equatable, Sendable {
    public let sourceID: String
    public let messageVersion: String

    public init?(evidence: [String: Any], displayedVersion: String, checked: Bool) {
        guard checked, evidence["source_type"] as? String == "mail",
              let id = evidence["source_id"] as? String, Self.matches(id, #"\Am[a-f0-9]{24}\z"#),
              Self.matches(displayedVersion, #"\A[a-f0-9]{64}\z"#),
              evidence["version_sha256"] as? String == displayedVersion else { return nil }
        sourceID = id
        messageVersion = displayedVersion
    }

    static func matches(_ value: String, _ pattern: String) -> Bool {
        value.range(of: pattern, options: .regularExpression) != nil
    }
}

/// A temporary review of one explicitly selected Mail snapshot with separate local access.
public struct SelectedMailAttachmentChoices: Decodable, Equatable, Sendable {
    public struct Choice: Decodable, Equatable, Sendable {
        public let path: [Int]
        public let name: String

        var valid: Bool {
            path.count <= 8 && path.allSatisfy { (0..<96).contains($0) }
                && (1...160).contains(name.unicodeScalars.count)
                && !name.contains("/") && !name.contains("\\")
                && !name.unicodeScalars.contains {
                    CharacterSet.controlCharacters.contains($0)
                        || (0x202A...0x202E).contains($0.value) || (0x2066...0x2069).contains($0.value)
                }
        }
    }

    public let ticket: String
    public let choices: [Choice]
    public let blocked: Int

    static func decode(_ object: [String: Any]) throws -> Self {
        let value = try JSONDecoder().decode(Self.self, from: JSONSerialization.data(withJSONObject: object))
        guard value.ticket.range(of: #"\A[a-f0-9]{32}\z"#, options: .regularExpression) != nil,
              value.choices.count <= 96, (0...96).contains(value.blocked),
              value.choices.count + value.blocked <= 96,
              value.choices.allSatisfy(\.valid),
              Set(value.choices.map(\.path)).count == value.choices.count else { throw AtlasError.core(code: "internal_error") }
        return value
    }
}

public struct SelectedMailAttachmentPreview: Decodable, Equatable, Sendable {
    public enum Status: String, Decodable, Equatable, Sendable {
        case extracted, unavailable
        case partialDocumentParts = "partial_document_parts"
        case partialOCR = "partial_ocr_required"
        case requiresOCR = "ocr_required"
    }

    public let status: Status
    public let name: String
    public let text: String
    public let truncated: Bool
    public let scanPages: [Int]?

    enum CodingKeys: String, CodingKey {
        case status, name, text, truncated
        case scanPages = "scan_pages"
    }

    static func decode(_ object: [String: Any], choice: SelectedMailAttachmentChoices.Choice) throws -> Self {
        let value = try JSONDecoder().decode(Self.self, from: JSONSerialization.data(withJSONObject: object))
        guard choice.valid, value.name == choice.name, value.text.unicodeScalars.count <= 100_000,
              value.truncated == false || value.text.unicodeScalars.count == 100_000,
              !(value.status == .unavailable || value.status == .requiresOCR) || (value.text.isEmpty && !value.truncated)
        else { throw AtlasError.core(code: "internal_error") }
        if let pages = value.scanPages {
            guard value.status == .partialOCR || value.status == .requiresOCR,
                  !pages.isEmpty, pages.count <= 2000, pages.allSatisfy({ (1...2000).contains($0) }),
                  pages == Array(Set(pages)).sorted() else { throw AtlasError.core(code: "internal_error") }
        }
        return value
    }
}

/// Readable text returned from at most three explicitly selected parts of one temporary review.
public struct SelectedMailAttachmentSearch: Decodable, Equatable, Sendable {
    public struct Part: Decodable, Equatable, Sendable {
        public struct Hit: Decodable, Equatable, Sendable {
            public let line: Int
            public let text: String
            public let clipped: Bool
            public let page: Int?
        }
        public let path: [Int]
        public let name: String
        public let status: SelectedMailAttachmentPreview.Status
        public let matches: [Hit]
        public let limited: Bool

        fileprivate var validMatches: Bool {
            let lines = matches.map(\.line)
            return matches.count <= 8 && lines == Array(Set(lines)).sorted()
                && matches.allSatisfy { (1...100_000).contains($0.line) && (1...280).contains($0.text.unicodeScalars.count)
                    && ($0.page.map { (1...2000).contains($0) } ?? true) }
                && (!(status == .unavailable || status == .requiresOCR) || (matches.isEmpty && !limited))
        }
    }

    public let parts: [Part]
    public let remaining: Int

    static func decode(_ object: [String: Any], choices: [SelectedMailAttachmentChoices.Choice]) throws -> Self {
        let reply = try JSONDecoder().decode(Self.self, from: JSONSerialization.data(withJSONObject: object))
        guard !reply.parts.isEmpty, reply.parts.count <= choices.count, (0...2).contains(reply.remaining),
              choices.count - reply.parts.count == reply.remaining,
              zip(reply.parts, choices).allSatisfy({ entry in
                  entry.0.path == entry.1.path && entry.0.name == entry.1.name && entry.0.validMatches
              })
        else { throw AtlasError.core(code: "internal_error") }
        return reply
    }
}

public struct SelectedMailAttachmentScanInput: Sendable {
    private struct Reply: Decodable {
        let format: String
        let page: Int?
        let ticket: String
        let path: [Int]
        let payloadDigest: String
        let scanBytes: String

        enum CodingKeys: String, CodingKey {
            case format, page, ticket, path
            case payloadDigest = "payload_digest"
            case scanBytes = "scan_bytes"
        }
    }

    public let data: Data
    public let page: Int?

    static func decode(_ object: [String: Any], choice: SelectedMailAttachmentChoices.Choice, ticket: String, page: Int?) throws -> Self {
        guard object.keys.contains("page"), choice.valid,
              let value = try? JSONDecoder().decode(Reply.self, from: JSONSerialization.data(withJSONObject: object)),
              value.page == page, value.ticket == ticket, value.path == choice.path,
              (page != nil ? value.format == ".pdf" : [".png", ".jpg", ".jpeg", ".heic"].contains(value.format)),
              value.scanBytes.utf8.count <= 2_666_668,
              let data = Data(base64Encoded: value.scanBytes), (1...2_000_000).contains(data.count),
              SHA256.hash(data: data).map({ String(format: "%02x", $0) }).joined() == value.payloadDigest
        else { throw AtlasError.core(code: "internal_error") }
        return Self(data: data, page: page)
    }
}

public struct SelectedMailAttachmentAccess: Decodable, Equatable, Sendable {
    public let enabled: Bool
    public let mailAccess: Bool

    enum CodingKeys: String, CodingKey {
        case enabled
        case mailAccess = "mail_access"
    }

    static func decode(_ object: [String: Any]) throws -> Self {
        let state = try JSONDecoder().decode(Self.self, from: JSONSerialization.data(withJSONObject: object))
        guard !state.enabled || state.mailAccess else { throw AtlasError.core(code: "internal_error") }
        return state
    }
}

/// A separate short-lived, explicitly requested search of existing locally indexed Mail. It never feeds Ask.
public struct MailboxAttachmentScope: Decodable, Equatable, Sendable {
    public let ticket: String
    public let indexedMessages: Int
    public let partialIndex: Bool

    enum CodingKeys: String, CodingKey {
        case ticket
        case indexedMessages = "indexed_messages"
        case partialIndex = "partial_index"
    }

    static func decode(_ object: [String: Any]) throws -> Self {
        let value = try JSONDecoder().decode(Self.self, from: JSONSerialization.data(withJSONObject: object))
        guard SelectedMailAttachmentTarget.matches(value.ticket, #"\A[a-f0-9]{32}\z"#),
              (0...40_000).contains(value.indexedMessages) else { throw AtlasError.core(code: "internal_error") }
        return value
    }
}

public struct MailboxAttachmentPage: Decodable, Equatable, Sendable {
    public struct Message: Decodable, Equatable, Identifiable, Sendable {
        public let sourceID: String
        public let bodyVersion: String
        public let messageDigest: String
        public let subject: String
        public let parts: [SelectedMailAttachmentSearch.Part]
        public let scans: [SelectedMailAttachmentSearch.Part]
        public var id: String { sourceID }

        enum CodingKeys: String, CodingKey {
            case subject, parts, scans
            case sourceID = "source_id"
            case bodyVersion = "body_version"
            case messageDigest = "message_sha256"
        }

        fileprivate var valid: Bool {
            SelectedMailAttachmentTarget.matches(sourceID, #"\Am[a-f0-9]{24}\z"#)
                && SelectedMailAttachmentTarget.matches(bodyVersion, #"\A[a-f0-9]{64}\z"#)
                && SelectedMailAttachmentTarget.matches(messageDigest, #"\A[a-f0-9]{64}\z"#)
                && subject.unicodeScalars.count <= 500 && (!parts.isEmpty || !scans.isEmpty) && parts.count <= 4 && scans.count <= 4
                && Set((parts + scans).map(\.path)).count == parts.count + scans.count
                && scans.allSatisfy {
                    SelectedMailAttachmentChoices.Choice(path: $0.path, name: $0.name).valid && $0.matches.isEmpty
                        && ($0.status == .requiresOCR || $0.status == .partialOCR)
                }
                && parts.allSatisfy {
                    SelectedMailAttachmentChoices.Choice(path: $0.path, name: $0.name).valid && $0.validMatches && !$0.matches.isEmpty
                }
        }
    }

    public let ticket: String
    public let messages: [Message]
    public let processed: Int
    public let incomplete: Int
    public let nextOffset: Int?

    enum CodingKeys: String, CodingKey {
        case ticket, messages, processed, incomplete
        case nextOffset = "next_offset"
    }

    static func decode(_ object: [String: Any], scope: MailboxAttachmentScope, offset: Int) throws -> Self {
        let value = try JSONDecoder().decode(Self.self, from: JSONSerialization.data(withJSONObject: object))
        guard value.ticket == scope.ticket, (1...12).contains(value.processed),
              (0..<scope.indexedMessages).contains(offset), offset + value.processed <= scope.indexedMessages,
              (0...value.processed).contains(value.incomplete), value.messages.count <= value.processed,
              Set(value.messages.map(\.id)).count == value.messages.count, value.messages.allSatisfy(\.valid),
              value.nextOffset == (offset + value.processed < scope.indexedMessages ? offset + value.processed : nil)
        else { throw AtlasError.core(code: "internal_error") }
        return value
    }
}

public struct MailboxAttachmentAnswer: Sendable, Equatable {
    public let text: String
    public let verified: Bool
    public let pages: [Int]

    static func decode(_ object: [String: Any], scope: MailboxAttachmentScope) throws -> Self {
        guard object["ticket"] as? String == scope.ticket,
              let reply = object["answer"] as? [String: Any], let text = reply["answer"] as? String,
              !text.isEmpty, text.unicodeScalars.count <= 100_000,
              let verification = reply["verification"] as? [String: Any], let status = verification["status"] as? String,
              let citations = reply["citations"] as? [[String: Any]],
              status != "verified" || !citations.isEmpty else { throw AtlasError.core(code: "internal_error") }
        var pages = Set<Int>()
        for citation in citations {
            guard let evidence = citation["evidence"] as? [String: Any],
                  evidence["source_type"] as? String == "mail_attachment",
                  let parent = evidence["locator"] as? [String: Any] else { throw AtlasError.core(code: "internal_error") }
            if let page = parent["page"] as? Int {
                guard (1...2000).contains(page) else { throw AtlasError.core(code: "internal_error") }
                pages.insert(page)
            }
        }
        return Self(text: text, verified: status == "verified", pages: pages.sorted())
    }
}
