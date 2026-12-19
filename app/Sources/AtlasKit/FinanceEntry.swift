import Foundation

public enum FinanceEntry {
    /// Interactive forms use the locale’s exact decimal separator. Legacy adapters that omit
    /// locale retain their documented two-decimal alternate-separator input.
    public static func amount(_ input: String, extendedPrecision: Bool = false, locale: Locale? = nil) -> String? {
        let written = input.trimmingCharacters(in: .whitespacesAndNewlines)
        let strict = locale != nil || extendedPrecision
        let separator = strict ? decimalSeparator(for: locale ?? Locale(identifier: "en_US_POSIX")) : ","
        guard let cleaned = canonicalSeparator(written, separator: separator, strict: strict) else { return nil }
        let pattern = extendedPrecision ? #"^[0-9]{1,12}(?:\.[0-9]{1,6})?$"# : #"^[0-9]{1,12}(?:\.[0-9]{1,2})?$"#
        guard cleaned.range(of: pattern, options: .regularExpression) != nil else { return nil }
        let parts = cleaned.split(separator: ".", omittingEmptySubsequences: false)
        let whole = parts[0].drop(while: { $0 == "0" })
        let entered = parts.count == 2 ? String(parts[1]) : ""
        let fraction = entered.count < 2 ? entered + String(repeating: "0", count: 2 - entered.count) : entered
        guard !whole.isEmpty || fraction.contains(where: { $0 != "0" }) else { return nil }
        return (whole.isEmpty ? "0" : String(whole)) + "." + fraction
    }

    static func canonicalSeparator(_ text: String, separator: String, strict: Bool) -> String? {
        // A dot under a comma-decimal locale may be grouping. Reject it, not just mixed separators.
        guard !strict || separator == "." || !text.contains(".") else { return nil }
        return text.replacingOccurrences(of: separator, with: ".")
    }

    public static func decimalSeparator(for locale: Locale) -> String {
        switch locale.decimalSeparator {
        case ",": return ","
        case "٫": return "٫"
        default: return "."
        }
    }

    public static func day(_ date: Date, timeZone: TimeZone = .current) -> String {
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.calendar = Calendar(identifier: .gregorian)
        format.timeZone = timeZone
        format.dateFormat = "yyyy-MM-dd"
        return format.string(from: date)
    }
}
