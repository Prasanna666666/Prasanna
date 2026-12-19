import Foundation

/// A provider-reported, read-only snapshot; never a trade, valuation estimate or live price promise.
public struct ConnectedPortfolio: Decodable, Sendable {
    public enum Status: String, Decodable, Sendable {
        case reported, unavailable
        case notPermitted = "not_permitted"
        case notConnected = "not_connected"
    }
    public struct Row: Decodable, Identifiable, Sendable {
        public let instrument: String
        public let currency: String
        public let valueMinor: Int64
        public let shareBPS: Int?
        public let lots: Int
        public let unitPriceMinor: Int64?
        public let priceObservedAt: String?
        public var id: String { instrument + ":" + currency }
        enum CodingKeys: String, CodingKey {
            case instrument, currency, lots
            case valueMinor = "value_minor", shareBPS = "share_bps", unitPriceMinor = "unit_price_minor", priceObservedAt = "price_observed_at"
        }
    }

    public let status: Status
    public let capturedAt: String?
    public let coverage: String?
    public let stale: Bool?
    public let instruments: [Row]?
    public let totalsByCurrency: [String: Int64]?

    enum CodingKeys: String, CodingKey {
        case status, coverage, stale, instruments
        case capturedAt = "captured_at", totalsByCurrency = "totals_by_currency"
    }

    public func verified() throws -> Self {
        guard status == .reported else { return self }
        guard let capturedAt, SourceAccessHistory.date(capturedAt) != nil,
              let coverage, ["complete", "partial"].contains(coverage), stale != nil,
              let instruments, instruments.count <= 250, Set(instruments.map(\.id)).count == instruments.count,
              let totalsByCurrency, coverage != "partial" || (totalsByCurrency.isEmpty && instruments.allSatisfy { $0.shareBPS == nil }),
              instruments.allSatisfy({ row in
                  (0...250_000_000_000_000).contains(row.valueMinor) && (1...250).contains(row.lots) && row.shareBPS.map { (0...10_000).contains($0) } != false &&
                  ((row.unitPriceMinor == nil && row.priceObservedAt == nil) ||
                   (row.unitPriceMinor.map { $0 >= 0 } == true && row.priceObservedAt.flatMap { SourceAccessHistory.date($0) } != nil))
              }) else { throw AtlasError.core(code: "internal_error") }
        if coverage == "complete" {
            var calculated: [String: Int64] = [:]
            for row in instruments {
                let added = calculated[row.currency, default: 0].addingReportingOverflow(row.valueMinor)
                guard !added.overflow else { throw AtlasError.core(code: "internal_error") }
                calculated[row.currency] = added.partialValue
            }
            guard totalsByCurrency == calculated,
                  calculated.count <= 1 || instruments.allSatisfy({ $0.shareBPS == nil }) else {
                throw AtlasError.core(code: "internal_error")
            }
        }
        return self
    }
}
