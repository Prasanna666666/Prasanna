import Foundation

/// Presentation facts for the Mail tiles, computed from the Core's structured fields only. No mail text is read here.
public enum MailTileFacts {
    /// The due window: a bill due in this many days or more shows a full ring.
    public static let dueWindowDays = 30.0

    /// One day of the date strip, newest first.
    public struct Day: Identifiable, Sendable {
        public let day: String
        public let items: [MailUseful.Item]
        public var id: String { day }
    }

    /// The calendar day ("yyyy-MM-dd") of an ISO date-time or a date; nil when absent or malformed.
    public static func dayKey(_ value: String?) -> String? {
        guard let value, value.count >= 10 else { return nil }
        let key = String(value.prefix(10))
        return dayFormatter().date(from: key) == nil ? nil : key
    }

    /// Items grouped by the day they arrived, newest day first. Items with no usable date form a last group keyed "".
    public static func byDay(_ items: [MailUseful.Item]) -> [Day] {
        let groups = Dictionary(grouping: items) { dayKey($0.date) ?? "" }
        return groups.keys.sorted(by: >).map { Day(day: $0, items: groups[$0] ?? []) }
    }

    /// A short day label such as "27 Dec" for the strip.
    public static func shortDate(_ key: String) -> String {
        guard let day = dayFormatter().date(from: key) else { return "Undated" }
        let out = DateFormatter()
        out.locale = Locale(identifier: "en_US_POSIX"); out.timeZone = TimeZone(identifier: "UTC"); out.dateFormat = "d MMM"
        return out.string(from: day)
    }

    /// The one-word label of a kind.
    public static func label(_ kind: String) -> String {
        switch kind {
        case "bill": return "Bill"
        case "appointment_travel": return "Travel"
        case "delivery": return "Delivery"
        case "reply_owed": return "Reply"
        case "deadline": return "Deadline"
        default: return "Mail"
        }
    }

    /// An SF Symbol name for a kind.
    public static func symbol(_ kind: String) -> String {
        switch kind {
        case "bill": return "creditcard"
        case "appointment_travel": return "airplane"
        case "delivery": return "shippingbox"
        case "reply_owed": return "arrowshape.turn.up.left"
        case "deadline": return "flag"
        default: return "envelope"
        }
    }

    /// The sender's first letter, for a reply tile.
    public static func initial(_ sender: String) -> String {
        guard let scalar = sender.unicodeScalars.first(where: { CharacterSet.letters.contains($0) }) else { return "?" }
        return String(Character(scalar)).uppercased()
    }

    /// The share of the due window still ahead: 1 at 30 days or more, 0 when due or past. Nil without a due day.
    public static func dueFraction(_ due: String?, now: Date = Date()) -> Double? {
        guard let key = dayKey(due), let day = dayFormatter().date(from: key) else { return nil }
        let days = day.timeIntervalSince(now) / 86_400
        return min(1, max(0, days / dueWindowDays))
    }

    private static func dayFormatter() -> DateFormatter {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(identifier: "UTC")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }
}
