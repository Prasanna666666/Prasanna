import Foundation

public struct TravelBookingPreview: Decodable, Sendable {
    /// Each supported bridge currency has an explicit exact decimal scale. No floating point.
    private static let connectorCurrencyDigits = [
        "EUR": 2, "USD": 2, "GBP": 2, "INR": 2, "CAD": 2, "AUD": 2, "CHF": 2,
        "JPY": 0, "KRW": 0, "BHD": 3, "KWD": 3, "OMR": 3,
    ]

    public static func displayAmount(_ amount: Int64, currency: String, locale: Locale = .current) -> String {
        guard let digits = connectorCurrencyDigits[currency] else {
            // Unknown unit is never guessed, even for an old stored receipt.
            return "\(amount.formatted()) \(currency) minor units"
        }
        let denominator = (0..<digits).reduce(1) { scale, _ in scale * 10 }
        let exact = Decimal(amount) / Decimal(denominator)
        return "\(exact.formatted(.currency(code: currency).precision(.fractionLength(digits)).locale(locale))) (\(currency))"
    }

    public enum Status: String, Decodable, Sendable {
        case reported = "reported_offer"
        case unavailable
        case notConnected = "not_connected"
        case noMatch = "no_match"
        case expired
    }

    public struct Offer: Decodable, Equatable, Identifiable, Sendable {
        public let id: String
        public let provider: String
        public let itinerary: String
        public let currency: String
        public let totalMinor: Int64
        public let travellers: Int
        public let expiresAt: String
        public let refundPolicy: String
        public let refundFeeMinor: Int64?
        public let refundBefore: String?

        public var nextChange: Date? {
            let time = ISO8601DateFormatter()
            let expiry = time.date(from: expiresAt)
            guard let expiry else { return nil }
            guard refundPolicy == "refundable" else { return expiry }
            guard let refundBefore, let deadline = time.date(from: refundBefore) else { return nil }
            return min(expiry, deadline)
        }

        public func canReview(at now: Date) -> Bool {
            nextChange.map { now < $0 } ?? false
        }

        public var exactApprovalPayload: [String: Any] {
            ["id": id, "provider": provider, "itinerary": itinerary, "currency": currency, "total_minor": totalMinor, "travellers": travellers,
             "expires_at": expiresAt, "refund_policy": refundPolicy, "refund_fee_minor": refundFeeMinor as Any? ?? NSNull(),
             "refund_before": refundBefore as Any? ?? NSNull()]
        }

        enum CodingKeys: String, CodingKey {
            case id, provider, itinerary, currency, travellers
            case totalMinor = "total_minor", expiresAt = "expires_at", refundPolicy = "refund_policy"
            case refundFeeMinor = "refund_fee_minor", refundBefore = "refund_before"
        }
    }

    public let status: Status
    public let offer: Offer?
}
