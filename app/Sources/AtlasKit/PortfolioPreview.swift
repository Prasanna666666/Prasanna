import Foundation

/// A one-time local read of the owner's snapshot. Dates are source dates, not current prices.
public struct PortfolioPreview: Decodable, Sendable {
    public enum Status: String, Decodable, Equatable, Sendable {
        case empty
        case missingFX = "missing_fx"
        case noPositiveTotal = "no_positive_total"
        case pricedSnapshot = "priced_snapshot"
    }

    public struct Exposure: Decodable, Sendable {
        public let instrument: String
        public let currency: String
        public let valueMinor: Int64
        public let actualBps: Int?
        public let targetBps: Int?
        public let differenceBps: Int?
        public let sources: [[String]]?

        public var suppliedPositions: [PositionReference] {
            (sources ?? []).compactMap { fields in
                guard fields.count == 3, fields.allSatisfy({ (1...100).contains($0.utf8.count) }) else { return nil }
                return .init(account: fields[0], pie: fields[1], position: fields[2])
            }
        }

        public struct PositionReference: Equatable, Sendable {
            public let account: String
            public let pie: String
            public let position: String
        }

        enum CodingKeys: String, CodingKey {
            case instrument = "instrument_id", currency, valueMinor = "value_minor", sources
            case actualBps = "actual_bps", targetBps = "target_bps", differenceBps = "difference_bps"
        }
    }

    public struct Performance: Decodable, Sendable {
        public let start: String
        public let end: String
        public let currency: String
        public let periodCount: Int
        public let returnBps: Int
        public let netExternalFlowMinor: Int64
        public let depositedMinor: Int64?
        public let withdrawnMinor: Int64?
        public let valueChangeExcludingFlowsMinor: Int64?

        enum CodingKeys: String, CodingKey {
            case start, end, currency, periodCount = "period_count", returnBps = "return_bps"
            case netExternalFlowMinor = "net_external_flow_minor"
            case depositedMinor = "deposited_minor", withdrawnMinor = "withdrawn_minor"
            case valueChangeExcludingFlowsMinor = "value_change_excluding_flows_minor"
        }
    }

    public struct FXAssumptions: Decodable, Sendable {
        public struct Rate: Decodable, Sendable {
            public let currency: String
            public let reportingMinor: Int64
            public let originalMinor: Int64
            public let source: String
            enum CodingKeys: String, CodingKey {
                case currency, source, reportingMinor = "reporting_minor", originalMinor = "original_minor"
            }
        }

        public let asOf: String
        public let reportingCurrency: String
        public let rates: [Rate]
        enum CodingKeys: String, CodingKey { case asOf = "as_of", reportingCurrency = "reporting_currency", rates }
    }

    public struct ObservedDrawdown: Decodable, Sendable {
        public let dropBps: Int
        public let peak: String?
        public let trough: String?

        enum CodingKeys: String, CodingKey { case dropBps = "drop_bps", peak, trough }

        public func isConsistent(with performance: Performance) -> Bool {
            guard (0...10000).contains(dropBps) else { return false }
            guard let peak, let trough else { return dropBps == 0 && self.peak == nil && self.trough == nil }
            return performance.start <= peak && peak < trough && trough <= performance.end
        }
    }

    public struct Attribution: Decodable, Sendable {
        public let currency: String
        public let start: String
        public let end: String
        public let eventCount: Int
        public let retainedIncomeMinor: Int64?
        public let chargedFeeMinor: Int64?
        public let withheldTaxMinor: Int64?
        public let unattributedChangeMinor: Int64

        enum CodingKeys: String, CodingKey {
            case currency, start, end, eventCount = "event_count"
            case retainedIncomeMinor = "retained_income_minor", chargedFeeMinor = "charged_fee_minor"
            case withheldTaxMinor = "withheld_tax_minor", unattributedChangeMinor = "unattributed_change_minor"
        }
    }

    public struct Concentration: Decodable, Sendable {
        public let largestInstruments: [String]
        public let largestShareBps: Int
        public let topFiveShareBps: Int
        public let instrumentsAcrossPies: [String]

        enum CodingKeys: String, CodingKey {
            case largestInstruments = "largest_instruments", largestShareBps = "largest_share_bps"
            case topFiveShareBps = "top_five_share_bps", instrumentsAcrossPies = "instruments_across_pies"
        }
    }

    public struct FundOverlap: Decodable, Sendable {
        public struct Row: Decodable, Sendable, Identifiable {
            public let id: String
            public let fundIDs: [String]
            public let knownBps: Int

            enum CodingKeys: String, CodingKey {
                case id = "instrument_id", fundIDs = "fund_ids", knownBps = "known_bps"
            }
        }

        public let fundValueBps: Int
        public let disclosedValueBps: Int
        public let overlappingCount: Int
        public let rows: [Row]

        enum CodingKeys: String, CodingKey {
            case fundValueBps = "fund_value_bps", disclosedValueBps = "disclosed_value_bps", overlappingCount = "overlapping_count", rows
        }
    }

    public struct FeeScenario: Decodable, Sendable {
        public let currency: String
        public let years: Int
        public let grossReturnBps: Int
        public let currentFeeBps: Int
        public let alternativeFeeBps: Int
        public let startingMinor: Int64
        public let noFeeMinor: Int64
        public let currentMinor: Int64
        public let alternativeMinor: Int64
        public let alternativeDeltaMinor: Int64

        enum CodingKeys: String, CodingKey {
            case currency, years
            case grossReturnBps = "gross_return_bps", currentFeeBps = "current_fee_bps", alternativeFeeBps = "alternative_fee_bps"
            case startingMinor = "starting_minor", noFeeMinor = "no_fee_minor", currentMinor = "current_minor"
            case alternativeMinor = "alternative_minor", alternativeDeltaMinor = "alternative_delta_minor"
        }
    }

    public struct Benchmark: Decodable, Sendable {
        public let label: String
        public let returnBps: Int
        public let portfolioMinusBps: Int

        enum CodingKeys: String, CodingKey {
            case label, returnBps = "return_bps", portfolioMinusBps = "portfolio_minus_bps"
        }
    }

    public let fundOverlap: FundOverlap?
    public let attribution: Attribution?
    public let benchmark: Benchmark?
    public let feeScenario: FeeScenario?
    public let concentration: Concentration?
    public let performance: Performance?
    public let observedDrawdown: ObservedDrawdown?
    public let fx: FXAssumptions?
    public let snapshotSHA256: String?
    public let pricedOn: String
    public let totalsByCurrency: [String: Int64]
    public let reportingCurrency: String?
    public let totalMinor: Int64?
    public let exposures: [Exposure]
    public let status: Status

    enum CodingKeys: String, CodingKey {
        case pricedOn = "priced_on", totalsByCurrency = "totals_by_currency", exposures, status, performance, concentration
        case observedDrawdown = "observed_drawdown", fx, snapshotSHA256 = "snapshot_sha256"
        case reportingCurrency = "reporting_currency", totalMinor = "total_minor"
        case feeScenario = "fee_scenario", benchmark, fundOverlap = "fund_overlap", attribution
    }
}

extension PortfolioPreview {
    public struct AllocationScenario: Equatable, Sendable {
        public struct Change: Equatable, Sendable {
            public let beforeMinor: Int64
            public let afterMinor: Int64
            public let beforeBps: Int
            public let afterBps: Int
        }
        public let currency: String
        public let source: Change
        public let destination: Change
    }

    /// A fixed-value illustration on the imported snapshot, not an order or a price prediction.
    public func allocationScenario(from: String, to: String, amount: String) -> AllocationScenario? {
        let input = amount.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let (currency, total) = allocationTotal,
              total > 0, from != to, input.range(of: #"^[0-9]{1,16}$"#, options: .regularExpression) != nil,
              let shifted = Int64(input), shifted > 0 else { return nil }
        var values: [String: Int64] = [:]
        var remaining = total
        for row in exposures {
            guard row.currency == currency, (0...remaining).contains(row.valueMinor),
                  values.updateValue(row.valueMinor, forKey: row.instrument) == nil else { return nil }
            remaining -= row.valueMinor
        }
        guard remaining == 0, let source = values[from], let destination = values[to], shifted <= source else { return nil }
        // Non-negative, reconciled values guarantee destination + shifted cannot exceed total.
        return .init(currency: currency, source: change(source, source - shifted, total: total),
                     destination: change(destination, destination + shifted, total: total))
    }

    public var allocationTotal: (currency: String, total: Int64)? {
        guard status == .pricedSnapshot else { return nil }
        if let fx {
            guard fx.asOf == pricedOn, let reportingCurrency, reportingCurrency == fx.reportingCurrency,
                  let totalMinor, totalMinor > 0 else { return nil }
            return (reportingCurrency, totalMinor)
        }
        guard totalsByCurrency.count == 1, let (currency, total) = totalsByCurrency.first, total > 0 else { return nil }
        return (currency, total)
    }

    private func change(_ before: Int64, _ after: Int64, total: Int64) -> AllocationScenario.Change {
        func basisPoints(_ value: Int64) -> Int {
            var scaled = Decimal(value) * 10_000 / Decimal(total)
            var rounded = Decimal()
            NSDecimalRound(&rounded, &scaled, 0, .plain)
            return NSDecimalNumber(decimal: rounded).intValue
        }
        return .init(beforeMinor: before, afterMinor: after, beforeBps: basisPoints(before), afterBps: basisPoints(after))
    }
}

extension PortfolioPreview {
    public struct SnapshotComparison: Equatable, Sendable {
        public let earlier: String
        public let later: String
        public let currency: String
        public let earlierMinor: Int64
        public let laterMinor: Int64

        // Two nonnegative reconciled Int64 totals cannot overflow their difference.
        public var differenceMinor: Int64 { laterMinor - earlierMinor }
    }

    /// Value difference only: no return, FX conversion, or assumption about cash flows.
    public func compareSnapshot(_ other: Self) -> SnapshotComparison? {
        guard pricedOn != other.pricedOn,
              let left = comparableTotal, let right = other.comparableTotal, left.currency == right.currency else { return nil }
        if pricedOn < other.pricedOn {
            return .init(earlier: pricedOn, later: other.pricedOn, currency: left.currency,
                         earlierMinor: left.total, laterMinor: right.total)
        }
        return .init(earlier: other.pricedOn, later: pricedOn, currency: left.currency,
                     earlierMinor: right.total, laterMinor: left.total)
    }

    private var comparableTotal: (currency: String, total: Int64)? {
        guard status == .pricedSnapshot, totalsByCurrency.count == 1, let (currency, total) = totalsByCurrency.first,
              total > 0 else { return nil }
        let dateFormat = ISO8601DateFormatter()
        let stamp = pricedOn + "T00:00:00Z"
        guard let day = dateFormat.date(from: stamp), dateFormat.string(from: day) == stamp else { return nil }
        var remaining = total
        var seen = Set<String>()
        for row in exposures {
            guard row.currency == currency, (0...remaining).contains(row.valueMinor),
                  seen.insert(row.instrument).inserted else { return nil }
            remaining -= row.valueMinor
        }
        return remaining == 0 ? (currency, total) : nil
    }
}


public struct SavedPortfolio: Decodable, Sendable {
    public let revision: Int
    public let preview: PortfolioPreview?
}


public enum SavedPortfolioIntent {
    /// Deliberately narrow phrases: general finance questions continue through ordinary Ask.
    public static func matches(_ text: String) -> Bool {
        let polished = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            .trimmingCharacters(in: CharacterSet(charactersIn: ".?"))
        return ["show my saved portfolio", "open my saved portfolio", "show my saved portfolio snapshot"].contains(polished)
    }
}
