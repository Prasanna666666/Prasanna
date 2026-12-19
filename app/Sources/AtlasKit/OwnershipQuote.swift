import Foundation

/// User-entered scenario only. Unknown costs and resale values never participate in a ranking.
public struct OwnershipQuote: Equatable {
    public var price = ""
    public var extraCost = ""
    public var resaleCredit = ""
    public var fit = Review.unknown
    public var condition = Review.unknown
    public var warranty = Review.unknown
    public var repairability = Review.unknown

    public enum Review: String, CaseIterable {
        case unknown = "Not checked", acceptable = "Meets my needs", concern = "Concern"
    }

    public var hasConcern: Bool {
        [fit, condition, warranty, repairability].contains(.concern)
    }
    public init() {}

    public func netCost(in currency: TripQuoteCurrency) throws -> Int? {
        let quoted = try currency.minorUnits(price)
        let extras = try currency.minorUnits(extraCost)
        let credit = try currency.minorUnits(resaleCredit)
        guard let quoted, let extras, let credit else { return nil }
        return quoted + extras - credit
    }

    public enum Comparison: Equatable {
        case incomplete, firstLower(Int), secondLower(Int), equal

        public init(first: Int?, second: Int?) {
            guard let first, let second else { self = .incomplete; return }
            let (delta, overflow) = first.subtractingReportingOverflow(second)
            guard !overflow, delta != Int.min else { self = .incomplete; return }
            if delta < 0 { self = .firstLower(-delta) }
            else if delta > 0 { self = .secondLower(delta) }
            else { self = .equal }
        }
    }
}
