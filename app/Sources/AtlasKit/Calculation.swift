import Foundation

/// A signed Core calculation result. Numeric text stays in the exact wire form.
public enum Calculation: Equatable, Sendable {
    case exact(String)
    case fraction(String, approximate: String)

    public init?(_ payload: [String: Any]) {
        guard payload["kind"] as? String == "arithmetic",
              let value = payload["value"] as? String, !value.isEmpty,
              let exact = payload["exact"] as? Bool else { return nil }
        if exact {
            guard payload["approximate"] is NSNull else { return nil }
            self = .exact(value)
        } else {
            guard let approximate = payload["approximate"] as? String, !approximate.isEmpty else { return nil }
            self = .fraction(value, approximate: approximate)
        }
    }
}

extension CoreClient {
    public func calculate(_ expression: String) throws -> Calculation {
        guard let result = Calculation(try compute(kind: "arithmetic", args: [expression])) else {
            throw AtlasError.core(code: "internal_error")
        }
        return result
    }
}

public enum CalculationMode: String, CaseIterable, Identifiable, Sendable {
    case arithmetic, convert
    case civilDays = "days_between"
    case moveDays = "add_days"
    case moveMonths = "add_months"
    case weekday
    case elapsed = "elapsed_seconds"
    case moneySum = "money_sum"
    case applyRate = "apply_rate"

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .arithmetic: return "Arithmetic"
        case .convert: return "Convert units"
        case .civilDays: return "Days between dates"
        case .moveDays: return "Add or subtract days"
        case .moveMonths: return "Add or subtract months"
        case .weekday: return "Day of the week"
        case .elapsed: return "Time between two instants"
        case .moneySum: return "Add amounts in one currency"
        case .applyRate: return "Use a supplied exchange rate"
        }
    }

    public var fields: [String] {
        switch self {
        case .arithmetic: return ["Expression, for example (12 + 3) / 4"]
        case .convert: return ["Value", "From unit (e.g. km)", "To unit (e.g. m)"]
        case .civilDays: return ["Start date (YYYY-MM-DD)", "End date (YYYY-MM-DD)"]
        case .moveDays: return ["Start date (YYYY-MM-DD)", "Days, e.g. -2"]
        case .moveMonths: return ["Start date (YYYY-MM-DD)", "Months, e.g. 1"]
        case .weekday: return ["Date (YYYY-MM-DD)"]
        case .elapsed: return ["Start, e.g. 2026-10-25T02:30:00+02:00", "End, e.g. 2026-10-25T02:30:00+01:00"]
        case .moneySum: return ["Currency label, e.g. EUR", "First amount", "Second amount"]
        case .applyRate: return ["Amount", "From currency label, e.g. EUR", "To currency label, e.g. INR", "Target units per source unit", "Rate date (YYYY-MM-DD)"]
        }
    }

    public var guidance: String? {
        switch self {
        case .arithmetic: return nil
        case .convert: return "Use unit names such as cm, ha, ft2, kg, ml, gal_us, gal_imp, kwh, mps, mph, or c and f. Atlas won’t convert between different kinds of units."
        case .civilDays, .moveDays, .moveMonths, .weekday: return "Date-only Gregorian calendar. Times and time zones don’t affect this calculation."
        case .elapsed: return "Use Z or a numeric UTC offset on both values. The same wall-clock reading can refer to two different instants."
        case .moneySum: return "Use decimal points and no grouping. Both amounts must already be in the same currency. Atlas won’t round to a payment amount."
        case .applyRate: return "Use decimal points and no grouping. Atlas multiplies by the rate you enter. It doesn’t look up or verify the rate or round for payment."
        }
    }

    fileprivate var rule: String {
        switch self {
        case .arithmetic: return "rational_expression"
        case .convert: return "exact_affine_units"
        case .civilDays: return "gregorian_day_difference"
        case .moveDays: return "gregorian_add_days"
        case .moveMonths: return "gregorian_clamp_month"
        case .weekday: return "gregorian_weekday"
        case .elapsed: return "offset_instant_seconds"
        case .moneySum: return "same_currency_decimals"
        case .applyRate: return "owner_dated_rate"
        }
    }
}

public struct CalculationDetail: Equatable, Sendable {
    public let exactValue: String
    public let isFraction: Bool
    public let approximate: String?
    public let basis: String
    public let unit: String?
    public let clamped: Bool

    public init?(_ raw: [String: Any], mode: CalculationMode, args: [String]) {
        guard args.count == mode.fields.count, raw["kind"] as? String == mode.rawValue,
              let value = raw["value"] as? String, !value.isEmpty, value.utf8.count <= 1600,
              let decimal = raw["exact"] as? Bool, let clamped = raw["clamped"] as? Bool,
              let proof = raw["basis"] as? [String: Any], proof["method"] as? String == "exact_code_v1",
              proof["rule"] as? String == mode.rule else { return nil }
        let approx = raw["approximate"] as? String
        if decimal {
            guard raw["approximate"] is NSNull else { return nil }
        } else {
            guard value.range(of: #"\A-?[0-9]+/[1-9][0-9]*\z"#, options: .regularExpression) != nil,
                  let approx, approx.range(of: #"\A-?[0-9]+(\.[0-9]+)?\z"#, options: .regularExpression) != nil,
                  approx.utf8.count <= 500 else { return nil }
        }
        let note: String
        let resultUnit: String?
        switch mode {
        case .arithmetic:
            note = "Evaluated the expression with exact fractions."
            resultUnit = nil
        case .convert:
            guard proof["source_unit"] as? String == args[1], proof["target_unit"] as? String == args[2],
                  let factor = Self.ratio(proof["multiplier"]), let shift = Self.ratio(proof["addend"]) else { return nil }
            note = "Exact rule: input × (\(factor)) + (\(shift))."
            resultUnit = args[2]
        case .civilDays:
            note = "End date minus start date in the Gregorian calendar, not hours elapsed."
            resultUnit = "days"
        case .moveDays, .weekday:
            note = "Calculated in the Gregorian calendar."
            resultUnit = nil
        case .moveMonths:
            note = clamped ? "The target month is shorter; Atlas used its last day." : "Kept the original day of the month."
            resultUnit = nil
        case .elapsed:
            note = "End instant minus start instant using the supplied UTC offsets."
            resultUnit = "seconds"
        case .moneySum:
            guard proof["target_currency"] as? String == args[0] else { return nil }
            note = "Added the entered amounts in one currency, without payment rounding."
            resultUnit = args[0]
        case .applyRate:
            guard proof["source_currency"] as? String == args[1], proof["target_currency"] as? String == args[2],
                  proof["rate_date"] as? String == args[4], Self.ratio(proof["multiplier"]) != nil else { return nil }
            note = "Used your rate of \(args[3]) \(args[2]) per \(args[1]), dated \(args[4]). Not a live or verified rate."
            resultUnit = args[2]
        }
        self.exactValue = value
        self.isFraction = !decimal
        self.approximate = approx
        self.clamped = clamped
        self.basis = note
        self.unit = resultUnit
    }

    private static func ratio(_ value: Any?) -> String? {
        guard let value = value as? String, value.utf8.count <= 401,
              value.range(of: #"\A-?[0-9]+(/[1-9][0-9]*)?\z"#, options: .regularExpression) != nil else { return nil }
        return value
    }
}
