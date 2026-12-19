import Foundation

public struct LocalTimePreview: Decodable, Sendable {
    public enum State: String, Decodable, Sendable { case exact, ambiguous, nonexistent }

    public struct Choice: Decodable, Identifiable, Sendable {
        public let utc: String
        public let offsetSeconds: Int

        public var id: String { utc }
        public var instant: Date? { ISO8601DateFormatter().date(from: utc) }
        public var offsetLabel: String {
            // The Core bounds this field strictly to less than one day in either direction.
            guard (-86_399...86_399).contains(offsetSeconds) else { return "Unknown offset" }
            let sign = offsetSeconds < 0 ? "−" : "+"
            let magnitude = abs(offsetSeconds)
            let hhmm = String(format: "%02d:%02d", magnitude / 3600, magnitude % 3600 / 60)
            let seconds = magnitude % 60
            return "UTC" + sign + hhmm + (seconds == 0 ? "" : String(format: ":%02d", seconds))
        }

        enum CodingKeys: String, CodingKey { case utc, offsetSeconds = "offset_seconds" }
    }

    public let localMinute: String
    public let timeZone: String
    public let state: State
    public let choices: [Choice]

    enum CodingKeys: String, CodingKey { case localMinute = "local_minute", timeZone = "time_zone", state, choices }
}


public enum ScheduledTimeLabel {
    /// Only named zones shared with the Core, never a guess from an abbreviation or a raw UTC offset.
    public static func supportedZone(_ zone: TimeZone) -> String? {
        let name = zone.identifier
        if name == "GMT" || name == "UTC" { return "Etc/UTC" }
        // Apple may expose this IANA zone under its older spelling.
        if name == "Asia/Calcutta" || name == "Asia/Kolkata" { return "Asia/Kolkata" }
        return TimeZone.knownTimeZoneIdentifiers.contains(name) ? name : nil
    }

    /// Display the exact saved instant in its recorded zone, with the offset that disambiguates a repeated hour.
    public static func preview(_ instant: Date, zone: String) -> String? {
        guard let timeZone = TimeZone(identifier: zone) else { return nil }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.timeZone = timeZone
        format.dateFormat = "yyyy-MM-dd HH:mm:ss XXX"
        return format.string(from: instant) + " · " + zone
    }

    public static func saved(_ timestamp: String?, zone: String?) -> String? {
        guard let timestamp, !timestamp.isEmpty else { return nil }
        guard let zone, let instant = ISO8601DateFormatter().date(from: timestamp),
              let local = preview(instant, zone: zone) else { return timestamp }
        return local
    }
}

public enum RecordedCivilDay {
    /// A due date is a calendar day, not midnight to be converted through the device time zone.
    public static func display(_ value: String, locale: Locale) -> String? {
        guard value.range(of: #"\A[0-9]{4}-[0-9]{2}-[0-9]{2}\z"#, options: .regularExpression) != nil else { return nil }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.calendar = Calendar(identifier: .gregorian)
        format.timeZone = TimeZone(secondsFromGMT: 0)
        format.isLenient = false
        format.dateFormat = "yyyy-MM-dd"
        guard let day = format.date(from: value), format.string(from: day) == value else { return nil }
        format.locale = locale
        format.calendar = Calendar(identifier: .gregorian)
        format.timeZone = TimeZone(secondsFromGMT: 0)
        format.setLocalizedDateFormatFromTemplate("yMMMd")
        return format.string(from: day)
    }
}
