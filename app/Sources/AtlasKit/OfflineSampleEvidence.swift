import Foundation

public struct OfflineSampleEvidence: Decodable, Sendable {
    public let status: String
    public let question: String
    public let sample: String
    public let quotes: [String]

    public var verifiedQuote: String? {
        guard status == "verified_quotes", quotes.count == 1, let quote = quotes.first,
              !quote.isEmpty, sample.range(of: quote, options: .literal) != nil else { return nil }
        return quote
    }
}
