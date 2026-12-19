import Foundation

public struct PurchasePreview: Decodable, Equatable, Sendable {
    public struct Offer: Decodable, Equatable, Sendable {
        public let id: String
        public let vendor: String
        public let item: String
        public let quantity: Int
        public let destination: String
        public let currency: String
        public let totalMinor: Int64
        public let feesIncluded: Bool
        public let deliverBy: String
        public let expiresAt: String
        public let cancellation: String
        public let cancelBefore: String?
        public let cancelFeeMinor: Int64?
        public let returnTerms: String

        public var cutoff: Date? {
            guard let expiration = SourceAccessHistory.date(expiresAt) else { return nil }
            if cancellation == "cancellable" {
                guard let cancel = SourceAccessHistory.date(cancelBefore) else { return nil }
                return min(expiration, cancel)
            }
            return expiration
        }

        public var exactApprovalPayload: [String: Any] {
            ["id": id, "vendor": vendor, "item": item, "quantity": quantity, "destination": destination,
             "currency": currency, "total_minor": totalMinor, "fees_included": feesIncluded, "deliver_by": deliverBy,
             "expires_at": expiresAt, "cancellation": cancellation,
             "cancel_before": cancelBefore.map { $0 as Any } ?? NSNull(), "cancel_fee_minor": cancelFeeMinor.map { $0 as Any } ?? NSNull(),
             "return_terms": returnTerms]
        }

        enum CodingKeys: String, CodingKey {
            case id, vendor, item, quantity, destination, currency, cancellation
            case totalMinor = "total_minor", feesIncluded = "fees_included", deliverBy = "deliver_by", expiresAt = "expires_at"
            case cancelBefore = "cancel_before", cancelFeeMinor = "cancel_fee_minor", returnTerms = "return_terms"
        }
    }

    public let status: String
    public let offer: Offer?

    public func checkedOffer(requestedID: String, now: Date) -> Offer? {
        guard status == "reported_offer", let offer, offer.id == requestedID,
              offer.feesIncluded, (1...100).contains(offer.quantity), (0...1_000_000_000_000).contains(offer.totalMinor),
              offer.currency.range(of: #"^[A-Z]{3}$"#, options: .regularExpression) != nil,
              let cutoff = offer.cutoff, now < cutoff,
              ["not_cancellable", "cancellable"].contains(offer.cancellation) else { return nil }
        if offer.cancellation == "cancellable" {
            guard let fee = offer.cancelFeeMinor, (0...offer.totalMinor).contains(fee) else { return nil }
        } else if offer.cancelBefore != nil || offer.cancelFeeMinor != nil { return nil }
        return offer
    }
}
