import Foundation

public enum FinanceMonthEvidence: Equatable, Sendable {
    case loaded(Page), denied, changed, conflict

    public struct Row: Equatable, Sendable {
        public let id: String
        public let date: String
        public let amount: String
        public let income: Bool
        public let payee: String
        public let category: String
        public let trimmed: Bool
    }

    public struct Page: Equatable, Sendable {
        public let income: String
        public let expense: String
        public let net: String
        public let total: Int
        public let offset: Int
        public let rows: [Row]
        public let next: String?
        public let previous: String?
    }

    public static func matches(month: String, currency: String) -> Bool {
        month.range(of: #"\A[0-9]{4}-(0[1-9]|1[0-2])\z"#, options: .regularExpression) != nil
            && currency.range(of: #"\A[A-Z]{3}\z"#, options: .regularExpression) != nil
    }

    public static func decode(_ raw: [String: Any], month: String, currency: String) -> Self? {
        switch raw["state"] as? String {
        case "denied": return .denied
        case "changed": return .changed
        case "conflict": return .conflict
        case "ready": break
        default: return nil
        }
        guard raw["month"] as? String == month, raw["currency"] as? String == currency,
              let rows = raw["rows"] as? [[String: Any]], rows.count <= 25,
              let total = raw["count"] as? Int, let offset = raw["offset"] as? Int,
              offset >= 0, total >= offset, rows.count <= total - offset,
              let income = amount(raw, "income"), let expense = amount(raw, "expense"), let net = amount(raw, "net") else { return nil }
        let parsed = rows.compactMap { row($0, month: month, currency: currency) }
        guard parsed.count == rows.count, Set(parsed.map(\.id)).count == parsed.count else { return nil }
        let next = cursor(raw["next"]), previous = cursor(raw["previous"])
        guard (offset > 0) == (previous != nil), (offset + parsed.count < total) == (next != nil) else { return nil }
        return .loaded(Page(income: FinanceOutcome.money(income, currency: currency), expense: FinanceOutcome.money(expense, currency: currency),
                            net: FinanceOutcome.money(net, currency: currency), total: total, offset: offset, rows: parsed, next: next, previous: previous))
    }

    private static func row(_ raw: [String: Any], month: String, currency: String) -> Row? {
        guard let id = raw["record_id"] as? String, id.range(of: #"\A[A-Za-z0-9._-]{1,128}\z"#, options: .regularExpression) != nil,
              let date = raw["date"] as? String, date.hasPrefix(month + "-"), date.utf8.count == 10,
              let figure = amount(raw, "amount"), let kind = raw["kind"] as? String, ["income", "expense"].contains(kind),
              let payee = raw["payee"] as? String, let category = raw["category"] as? String,
              payee.unicodeScalars.count <= 120, category.unicodeScalars.count <= 120,
              let trimmed = raw["label_trimmed"] as? Bool else { return nil }
        return Row(id: id, date: date, amount: FinanceOutcome.money(figure, currency: currency), income: kind == "income", payee: payee, category: category, trimmed: trimmed)
    }

    private static func amount(_ raw: [String: Any], _ key: String) -> String? {
        guard let value = raw[key] as? String, value.utf8.count <= 40,
              value.range(of: #"\A-?[0-9]+\.[0-9]{2,6}\z"#, options: .regularExpression) != nil else { return nil }
        return value
    }

    private static func cursor(_ value: Any?) -> String? {
        guard let text = value as? String,
              text.range(of: #"\A(0|[1-9][0-9]{0,8}):[a-f0-9]{64}\z"#, options: .regularExpression) != nil else { return nil }
        return text
    }
}
