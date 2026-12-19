import Foundation

/// A planning-only weekly wall-clock interval, never a command to a device.
public struct HeatingInterval: Equatable, Identifiable, Sendable {
    public let id: UUID
    public let weekday: Int
    public let startMinute: Int
    public let endMinute: Int
    public let celsius: Decimal

    public init?(weekday: Int, start: String, end: String, celsius: String, id: UUID = UUID()) {
        guard (1...7).contains(weekday),
              let first = Self.minute(start), let last = Self.minute(end, allowEndOfDay: true), first < last,
              let value = Self.temperature(celsius) else { return nil }
        self.id = id
        self.weekday = weekday
        self.startMinute = first
        self.endMinute = last
        self.celsius = value
    }

    private static func minute(_ clock: String, allowEndOfDay: Bool = false) -> Int? {
        if allowEndOfDay && clock == "24:00" { return 1440 }
        let parts = clock.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 2, parts.allSatisfy({ $0.count == 2 }),
              let hour = Int(parts[0]), let minute = Int(parts[1]),
              (0...23).contains(hour), (0...59).contains(minute),
              label(hour * 60 + minute) == clock else { return nil }
        return hour * 60 + minute
    }

    private static func temperature(_ raw: String) -> Decimal? {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: ",", with: ".")
        guard text.range(of: #"^[0-9]{1,2}(?:\.[0-9])?$"#, options: .regularExpression) != nil,
              let value = Decimal(string: text, locale: Locale(identifier: "en_US_POSIX")),
              (Decimal(5)...Decimal(35)).contains(value) else { return nil }
        return value
    }

    public static func label(_ minute: Int) -> String { String(format: "%02d:%02d", minute / 60, minute % 60) }

    public func overlaps(_ other: Self) -> Bool {
        weekday == other.weekday && startMinute < other.endMinute && other.startMinute < endMinute
    }

    private static func civilFormat() -> DateFormatter {
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.calendar = Calendar(identifier: .gregorian)
        format.timeZone = TimeZone(secondsFromGMT: 0)
        format.isLenient = false
        format.dateFormat = "yyyy-MM-dd"
        return format
    }

    /// The local civil date determines weekday regardless of where the Mac is currently located.
    public static func weekday(on raw: String) -> Int? {
        let format = civilFormat()
        guard let date = format.date(from: raw), format.string(from: date) == raw else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = format.timeZone
        return (calendar.component(.weekday, from: date) + 5) % 7 + 1
    }

    /// Represent the final boundary of a day as 00:00 on the next civil date for Core's strict format.
    public static func wallInput(date raw: String, minute: Int) -> String? {
        let format = civilFormat()
        guard (0...1440).contains(minute), let date = format.date(from: raw), format.string(from: date) == raw else { return nil }
        guard minute == 1440 else { return raw + "T" + label(minute) }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = format.timeZone
        return calendar.date(byAdding: .day, value: 1, to: date).map { format.string(from: $0) + "T00:00" }
    }

    /// Time actually covered between uniquely resolved endpoints, which can differ from wall-clock minutes.
    public static func elapsedSeconds(from start: LocalTimePreview, to end: LocalTimePreview) -> Int? {
        guard start.timeZone == end.timeZone,
              let first = checkedInstant(start), let last = checkedInstant(end) else { return nil }
        let seconds = last.timeIntervalSince(first)
        guard seconds > 0, seconds <= 48 * 3600, seconds.rounded() == seconds else { return nil }
        return Int(seconds)
    }

    private static func checkedInstant(_ resolved: LocalTimePreview) -> Date? {
        guard resolved.state == .exact, resolved.choices.count == 1, let choice = resolved.choices.first,
              let date = choice.instant, let zone = TimeZone(identifier: resolved.timeZone),
              zone.secondsFromGMT(for: date) == choice.offsetSeconds else { return nil }
        let format = civilFormat()
        format.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        format.timeZone = zone
        return format.string(from: date) == resolved.localMinute + ":00" ? date : nil
    }

    /// A nominal week at rated input, not a meter reading or thermostat duty-cycle estimate.
    /// A clock-change week can be a different length. No energy is extrapolated from observations.
    public static func nominalWeekKWh(intervals: [Self], ratedWatts: String) -> Decimal? {
        let cleaned = ratedWatts.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !intervals.isEmpty, intervals.count <= 24,
              cleaned.range(of: #"^[0-9]{1,5}$"#, options: .regularExpression) != nil,
              let watts = Int(cleaned), (1...30_000).contains(watts) else { return nil }
        let minutes = intervals.reduce(0) { $0 + $1.endMinute - $1.startMinute }
        guard minutes <= 7 * 1440 else { return nil }
        for (index, interval) in intervals.enumerated() {
            if intervals.dropFirst(index + 1).contains(where: { interval.overlaps($0) }) { return nil }
        }
        return Decimal(watts * minutes) / Decimal(60_000)
    }
}

/// Bounded, versioned storage for a private plan. Decoding goes through the same checks as editing.
public struct HeatingPlan: Equatable, Sendable {
    public let zone: String
    public let intervals: [HeatingInterval]

    private struct Wire: Codable {
        struct Row: Codable {
            let id: UUID
            let weekday: Int
            let start: String
            let end: String
            let celsius: String
        }
        let version: Int
        let zone: String
        let rows: [Row]
    }

    public init?(zone: String, intervals: [HeatingInterval]) {
        guard (zone == "UTC" || TimeZone.knownTimeZoneIdentifiers.contains(zone)), (1...24).contains(intervals.count),
              Set(intervals.map(\.id)).count == intervals.count else { return nil }
        let ordered = intervals.sorted { ($0.weekday, $0.startMinute) < ($1.weekday, $1.startMinute) }
        guard !zip(ordered, ordered.dropFirst()).contains(where: { pair in pair.0.overlaps(pair.1) }) else { return nil }
        self.zone = zone
        self.intervals = ordered
    }

    public struct ActiveTarget: Equatable, Sendable {
        public let intervalID: UUID
        public let localDay: Date
        public let zone: String
        public let starts: Int
        public let ends: Int
        public let tenths: Int
    }

    /// An exact one-time suggestion; never schedule a write from a wall-clock recurrence.
    public func activeTarget(at instant: Date) -> ActiveTarget? {
        guard let timeZone = TimeZone(identifier: zone) else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        // Skip clock-change days rather than choosing an ambiguous boundary.
        guard let day = calendar.dateInterval(of: .day, for: instant), day.duration == 86_400 else { return nil }
        let parts = calendar.dateComponents([.weekday, .hour, .minute], from: instant)
        guard let weekday = parts.weekday, let hour = parts.hour, let minute = parts.minute else { return nil }
        let civil = (weekday + 5) % 7 + 1, moment = hour * 60 + minute
        guard let row = intervals.first(where: { $0.weekday == civil && $0.startMinute <= moment && moment < $0.endMinute }) else { return nil }
        return .init(intervalID: row.id, localDay: day.start, zone: zone, starts: row.startMinute, ends: row.endMinute,
                     tenths: NSDecimalNumber(decimal: row.celsius * 10).intValue)
    }

    public func encode() throws -> Data {
        let rows = intervals.map {
            Wire.Row(id: $0.id, weekday: $0.weekday, start: HeatingInterval.label($0.startMinute),
                     end: HeatingInterval.label($0.endMinute), celsius: NSDecimalNumber(decimal: $0.celsius).stringValue)
        }
        return try JSONEncoder().encode(Wire(version: 1, zone: zone, rows: rows))
    }

    public static func decode(_ data: Data) -> Self? {
        guard data.count <= 8_192, let wire = try? JSONDecoder().decode(Wire.self, from: data),
              wire.version == 1, (1...24).contains(wire.rows.count) else { return nil }
        let intervals = wire.rows.compactMap {
            HeatingInterval(weekday: $0.weekday, start: $0.start, end: $0.end, celsius: $0.celsius, id: $0.id)
        }
        guard intervals.count == wire.rows.count else { return nil }
        return Self(zone: wire.zone, intervals: intervals)
    }
}
