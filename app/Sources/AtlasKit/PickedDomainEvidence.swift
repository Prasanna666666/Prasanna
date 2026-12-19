import Foundation

/// A protected local domain that the owner can select for a single reviewed-file question.
public enum PickedDomain: String, CaseIterable, Decodable, Identifiable, Sendable {
    case finance, health

    public var id: String { rawValue }
    public var title: String { self == .finance ? "Finance" : "Health" }
}

public struct PickedDomainEvidence: Decodable, Sendable {
    public struct Citation: Decodable, Sendable {
        public struct Reference: Decodable, Sendable {
            public let id: String
            public let sourceType: String
            public let versionSHA: String

            enum CodingKeys: String, CodingKey {
                case id = "source_id"
                case sourceType = "source_type"
                case versionSHA = "version_sha256"
            }
        }

        public let evidence: Reference
        public let quote: String
    }

    public let status: String
    public let domain: PickedDomain
    public let originalSHA: String
    public let fileQuotes: [String]
    public let domainCitations: [Citation]

    enum CodingKeys: String, CodingKey {
        case status, domain
        case originalSHA = "original_sha256"
        case fileQuotes = "file_quotes"
        case domainCitations = "domain_citations"
    }

    public func matches(domain expected: PickedDomain, digest: String, preview: String) -> Bool {
        status == "verified_quotes" && domain == expected && originalSHA == digest
            && Self.checked(fileQuotes, citations: domainCitations, expected: expected, preview: preview)
    }

    static func checked(_ quotes: [String], citations: [Citation], expected: PickedDomain, preview: String) -> Bool {
        guard (1...2).contains(quotes.count), (1...2).contains(citations.count) else { return false }
        let exactText = quotes.allSatisfy {
            !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                && $0.unicodeScalars.count <= 1500 && preview.range(of: $0, options: .literal) != nil
        }
        return exactText && citations.allSatisfy {
            $0.evidence.sourceType == expected.rawValue
                && $0.evidence.id.range(of: #"\A[A-Za-z0-9_-]{8,64}\z"#, options: .regularExpression) != nil
                && $0.evidence.versionSHA.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil
                && !$0.quote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && $0.quote.unicodeScalars.count <= 1500
        }
    }
}


public struct ProviderDomainEvidence: Decodable, Sendable {
    public let status: String
    public let domain: PickedDomain
    public let originalSHA: String
    public let mailQuotes: [String]
    public let documentSHA: String?
    public let documentQuotes: [String]?
    public let domainCitations: [PickedDomainEvidence.Citation]

    enum CodingKeys: String, CodingKey {
        case status, domain
        case originalSHA = "original_sha256"
        case mailQuotes = "mail_quotes"
        case documentSHA = "document_sha256"
        case documentQuotes = "document_quotes"
        case domainCitations = "domain_citations"
    }

    public func matches(domain expected: PickedDomain, digest: String, preview: String,
                        document: (text: String, digest: String)? = nil) -> Bool {
        guard status == "verified_quotes", domain == expected, originalSHA == digest,
              PickedDomainEvidence.checked(mailQuotes, citations: domainCitations, expected: expected, preview: preview) else { return false }
        guard let document else { return documentSHA == nil && documentQuotes == nil }
        guard document.digest == documentSHA, let documentQuotes else { return false }
        return PickedDomainEvidence.checked(documentQuotes, citations: domainCitations, expected: expected, preview: document.text)
    }
}
