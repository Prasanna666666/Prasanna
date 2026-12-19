import Foundation

public struct TripComparison: Decodable, Sendable {
    public static func decode(_ data: Data) throws -> TripComparison {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(Self.self, from: data)
    }

    public struct Option: Decodable, Identifiable, Sendable {
        public let id: String
        public let missing: [String]
        public let totalMinor: Int?
        public let remainingBudgetMinor: Int?
        public let nonrefundableMinor: Int?
        public let refundMinor: Int?
        public let entry: String
        public let diet: String
        public let access: String
    }

    public let currency: String
    public let budgetMinor: Int?
    public let status: String
    public let options: [Option]
    public let lowestCostIds: [String]
    public let cancelOn: String?
    public let lowestCancellationLossIds: [String]?
}

public enum TripQuoteCurrency: String, CaseIterable {
    case eur = "EUR", inr = "INR", usd = "USD", gbp = "GBP", jpy = "JPY"

    private var scale: Int { self == .jpy ? 1 : 100 }

    public func minorUnits(_ raw: String, locale: Locale? = nil) throws -> Int? {
        let typed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !typed.isEmpty else { return nil }
        let separator = locale.map { FinanceEntry.decimalSeparator(for: $0) } ?? ","
        guard let cleaned = FinanceEntry.canonicalSeparator(typed, separator: separator, strict: locale != nil) else {
            throw AtlasError.core(code: "invalid_request")
        }
        let pattern = scale == 1 ? #"^[0-9]{1,9}$"# : #"^[0-9]{1,9}(\.[0-9]{1,2})?$"#
        guard cleaned.range(of: pattern, options: .regularExpression) != nil else { throw AtlasError.core(code: "invalid_request") }
        let pieces = cleaned.split(separator: ".")
        guard let whole = Int(pieces[0]) else { throw AtlasError.core(code: "invalid_request") }
        let fraction = pieces.count == 2 ? Int(String(pieces[1]) + (pieces[1].count == 1 ? "0" : "")) ?? 0 : 0
        let amount = whole * scale + fraction
        guard amount <= 999_999_999 else { throw AtlasError.core(code: "invalid_request") }
        return amount
    }

    public func displayed(_ minor: Int, locale: Locale = .current) -> String {
        TravelBookingPreview.displayAmount(Int64(minor), currency: rawValue, locale: locale)
    }
}

public enum TripQuoteReview: String, CaseIterable {
    case notChecked = "not_checked", reviewed, concern
    public var title: String {
        switch self {
        case .notChecked: return "Not checked"
        case .reviewed: return "Reviewed"
        case .concern: return "Concern"
        }
    }
}

public struct TripQuoteDraft: Equatable, Identifiable {
    public let id = UUID()
    public var transport = ""
    public var accommodation = ""
    public var other = ""
    public var nonrefundable = ""
    public var entry = TripQuoteReview.notChecked
    public var dietary = TripQuoteReview.notChecked
    public var accessibility = TripQuoteReview.notChecked
    public init() {}

    public var quoteID: String { id.uuidString.replacingOccurrences(of: "-", with: "") }

    fileprivate func payload(_ currency: TripQuoteCurrency, includesCancellation: Bool, locale: Locale?) throws -> [String: Any] {
        let amounts = try [transport, accommodation, other].map { try currency.minorUnits($0, locale: locale) }
        var result: [String: Any] = ["id": quoteID, "route_minor": amounts[0].map { $0 as Any } ?? NSNull(), "stay_minor": amounts[1].map { $0 as Any } ?? NSNull(),
                "other_minor": amounts[2].map { $0 as Any } ?? NSNull(), "entry": entry.rawValue, "diet": dietary.rawValue, "access": accessibility.rawValue]
        if includesCancellation {
            let loss = try currency.minorUnits(nonrefundable, locale: locale)
            if let loss {
                let supplied = amounts.compactMap { $0 }
                guard supplied.count == amounts.count, loss <= supplied.reduce(0, +) else { throw AtlasError.core(code: "invalid_request") }
            }
            result["nonrefundable_minor"] = loss.map { $0 as Any } ?? NSNull()
        }
        return result
    }
}

public struct TripQuoteForm: Equatable {
    public var currency = TripQuoteCurrency.eur
    public var budget = ""
    public var cancelOn = ""
    public var options = [TripQuoteDraft(), TripQuoteDraft()]
    public init() {}

    public func request(locale: Locale? = nil) throws -> Data {
        guard (2...8).contains(options.count), Set(options.map(\.quoteID)).count == options.count else { throw AtlasError.core(code: "invalid_request") }
        let cap = try currency.minorUnits(budget, locale: locale)
        let cancelDay = cancelOn.trimmingCharacters(in: .whitespacesAndNewlines)
        let includesCancellation = !cancelDay.isEmpty
        var body: [String: Any] = [
            "currency": currency.rawValue, "budget_minor": cap.map { $0 as Any } ?? NSNull(),
            "options": try options.map { try $0.payload(currency, includesCancellation: includesCancellation, locale: locale) },
        ]
        if includesCancellation {
            let format = ISO8601DateFormatter()
            format.formatOptions = [.withFullDate]
            guard let day = format.date(from: cancelDay), format.string(from: day) == cancelDay else { throw AtlasError.core(code: "invalid_request") }
            body["cancel_on"] = cancelDay
        }
        return try JSONSerialization.data(withJSONObject: body)
    }
}
