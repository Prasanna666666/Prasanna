import Foundation

public enum FinanceArchiveKind: String, Sendable {
    case documents = "document_amounts"
    case holdings
}

public enum FinanceArchivePage: Sendable {
    case denied, changed, conflict
    case ready(Page)

    public struct Row: Identifiable, Sendable {
        public let id: String
        public let title: String
        public let date: String
        public let amount: String
        public let details: [String]
    }

    public struct Page: Sendable {
        public let rows: [Row]
        public let total: Int
        public let offset: Int
        public let next: String?
        public let previous: String?
    }

    private static let size = 25
    private static let cursorPattern = #"\A(0|[1-9][0-9]{0,8}):[a-f0-9]{64}\z"#

    public static func matches(_ cursor: String) -> Bool { matches(cursor, cursorPattern) }

    public static func decode(_ raw: [String: Any], expecting kind: FinanceArchiveKind, cursor: String?) -> Self? {
        switch raw["state"] as? String {
        case "denied" where raw.count == 1: return .denied
        case "changed" where raw.count == 1: return .changed
        case "conflict" where raw.count == 1: return .conflict
        case "ready": break
        default: return nil
        }
        guard cursor.map(matches) ?? true else { return nil }
        let parts = cursor?.split(separator: ":")
        let requestedOffset = parts?.first.flatMap { Int(String($0)) } ?? 0
        guard raw["archive"] as? String == kind.rawValue,
              let total = raw["total"] as? Int, (0...999_999_999).contains(total),
              let offset = raw["offset"] as? Int, offset >= 0, offset == requestedOffset, offset.isMultiple(of: size),
              (offset == 0 || offset < total), let payload = raw["rows"] as? [[String: String]],
              payload.count == min(size, total - offset) else { return nil }
        let rows = payload.compactMap { row($0, archive: kind) }
        guard rows.count == payload.count, Set(rows.map(\.id)).count == rows.count else { return nil }
        let forward = raw["next"] as? String
        let back = raw["previous"] as? String
        guard validCursor(raw["next"], expected: offset + size < total ? offset + size : nil, fingerprint: parts?.last),
              validCursor(raw["previous"], expected: offset > 0 ? offset - size : nil, fingerprint: parts?.last),
              forward == nil || back == nil || forward?.split(separator: ":").last == back?.split(separator: ":").last
        else { return nil }
        return .ready(Page(rows: rows, total: total, offset: offset, next: forward, previous: back))
    }

    private static func validCursor(_ value: Any?, expected: Int?, fingerprint: Substring?) -> Bool {
        guard let expected else { return value is NSNull }
        guard let value = value as? String, matches(value) else { return false }
        let parts = value.split(separator: ":")
        guard parts.first == Substring(String(expected)) else { return false }
        return fingerprint == nil || parts.last == fingerprint
    }

    private static func matches(_ input: String, _ pattern: String) -> Bool {
        input.range(of: pattern, options: .regularExpression) != nil
    }

    private static func row(_ raw: [String: String], archive: FinanceArchiveKind) -> Row? {
        let pattern = archive == .documents ? #"\Alegacy-doc-[0-9a-f]{64}\z"# : #"\Alegacy-holding-[0-9]{1,19}\z"#
        let day = raw["date"], code = raw["currency"], value = raw["amount"]
        let dayPattern = #"\A[0-9]{4}-[0-9]{2}-[0-9]{2}\z"#
        guard let id = raw["id"], matches(id, pattern),
              let label = raw["label"], (1...160).contains(label.unicodeScalars.count),
              day.map({ matches($0, dayPattern) }) ?? true,
              code.map({ matches($0, #"\A[A-Z]{3}\z"#) }) ?? true,
              value.map(validMoney) ?? true else { return nil }
        var details: [String] = []
        let money = { (value: String) in code.map { FinanceOutcome.money(value, currency: $0) } ?? value + " (currency not recorded)" }
        if archive == .documents {
            if let vat = raw["vat"] {
                guard validMoney(vat) else { return nil }
                details.append("Recorded VAT: " + money(vat))
            }
            if let due = raw["due_date"] {
                guard matches(due, #"\A[0-9]{4}-[0-9]{2}-[0-9]{2}\z"#) else { return nil }
                details.append("Recorded due date: " + due)
            }
        } else {
            guard day != nil, code != nil, value != nil, let kind = raw["kind"], ["investment", "asset", "debt"].contains(kind) else { return nil }
            details.append(kind.capitalized)
            for (field, title) in [("cost", "Recorded cost"), ("unit_price", "Recorded unit price")] {
                if let amount = raw[field] {
                    guard validMoney(amount) else { return nil }
                    details.append(title + ": " + money(amount))
                }
            }
        }
        return Row(id: id, title: label, date: day ?? "Date not recorded", amount: value.map(money) ?? "Amount not recorded", details: details)
    }

    private static func validMoney(_ input: String) -> Bool {
        input.count <= 40 && matches(input, #"\A-?[0-9]+\.[0-9]{2,6}\z"#)
    }
}
