import Foundation

public struct HomeEnergyReport: Equatable, Sendable {
    public let start: Date
    public let end: Date
    public let measuredWh: Int
    public let estimatedWh: Int
    public let measuredSeconds: Int
    public let estimatedSeconds: Int
    public let missingSeconds: Int
    public let comparison: Comparison?
    public let changeComparison: ChangeComparison?
    public let measuredDays: [MeasuredDay]
    public let devices: [DeviceMeter]
    public let comfort: [ComfortReading]

    public struct DeviceMeter: Equatable, Sendable, Identifiable {
        public let id: String
        public let measuredWh: Int
        public let estimatedWh: Int
        public let measuredSeconds: Int
        public let estimatedSeconds: Int
        public let missingSeconds: Int
        public let days: [MeasuredDay]
    }

    public struct ComfortReading: Equatable, Sendable, Identifiable {
        public let id: Date
        public let temperatureTenths: Int
        public let humidityTenths: Int
        public let measured: Bool
    }

    public static func decimalTenths(_ value: Int) -> String {
        NSDecimalNumber(decimal: Decimal(value) / 10).stringValue
    }

    /// Flag a comparison only after both non-overlapping one-week periods are fully measured.
    public static func largeWeeklyChange(_ days: [MeasuredDay]) -> String? {
        guard let week = adjacentMeasuredWeeks(days), week.earlier.wattHours > 0, week.later.wattHours > 0 else { return nil }
        let before = Decimal(week.earlier.wattHours)
        let after = Decimal(week.later.wattHours)
        if after >= 2 * before { return "At least twice as much as the preceding complete week." }
        if 2 * after <= before { return "At most half as much as the preceding complete week." }
        return nil
    }

    public struct MeasuredDay: Equatable, Sendable, Identifiable {
        public let id: String
        public let energyWh: Int
    }

    public struct ChangeComparison: Equatable, Sendable {
        public let split: Date
        public let seconds: Int
        public let earlier: Int
        public let later: Int
    }

    public struct Comparison: Equatable, Sendable {
        public let split: Date
        public let earlier: Int
        public let later: Int
    }

    public static func kWh(_ wh: Int) -> String {
        NSDecimalNumber(decimal: Decimal(wh) / 1000).stringValue + " kWh"
    }

    /// Flat-rate scenario only, on measured watt-hours. An empty field or an ambiguous amount produces no estimate.
    public static func flatRateEUR(_ text: String) -> Decimal? {
        let cleaned = text.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: ",", with: ".")
        guard cleaned.range(of: #"^[0-9]{1,3}(?:\.[0-9]{1,4})?$"#, options: .regularExpression) != nil else { return nil }
        return Decimal(string: cleaned, locale: Locale(identifier: "en_US_POSIX"))
    }

    public static func energyCostEUR(wattHours: Int, at rate: Decimal) -> Decimal? {
        guard wattHours >= 0, rate >= 0, rate < 1000 else { return nil }
        var cost = Decimal(wattHours) * rate / 1000
        var rounded = Decimal()
        NSDecimalRound(&rounded, &cost, 2, .plain)
        return rounded
    }

    public struct RateChangeCost: Equatable, Sendable {
        public let earlierDays: Int
        public let laterDays: Int
        public let totalEUR: Decimal
    }

    /// The new rate starts on the supplied UTC day. Only complete UTC meter days count, with both rate periods represented.
    public static func rateChangeCost(
        measuredDays: [MeasuredDay], newRateDay: String, previousRate: Decimal, newRate: Decimal
    ) -> RateChangeCost? {
        let format = ISO8601DateFormatter()
        guard (0..<1000).contains(previousRate), (0..<1000).contains(newRate),
              let date = format.date(from: newRateDay + "T00:00:00Z"),
              format.string(from: date) == newRateDay + "T00:00:00Z" else { return nil }
        let earlier = measuredDays.filter { $0.id < newRateDay }
        let later = measuredDays.filter { $0.id >= newRateDay }
        guard !earlier.isEmpty, !later.isEmpty, measuredDays.allSatisfy({ $0.energyWh >= 0 }) else { return nil }
        let oldWh = earlier.reduce(Decimal.zero) { $0 + Decimal($1.energyWh) }
        let newWh = later.reduce(Decimal.zero) { $0 + Decimal($1.energyWh) }
        var cost = (oldWh * previousRate + newWh * newRate) / 1000
        var rounded = Decimal()
        NSDecimalRound(&rounded, &cost, 2, .plain)
        return .init(earlierDays: earlier.count, laterDays: later.count, totalEUR: rounded)
    }

    public struct MeasuredWeek: Equatable, Sendable {
        public let firstDay: String
        public let lastDay: String
        public let wattHours: Int
    }

    /// Compare two adjacent equal UTC windows. An omitted first day keeps the latest two measured weeks.
    public static func measuredPeriods(
        _ days: [MeasuredDay], firstDay: String? = nil, length: Int = 7
    ) -> (earlier: MeasuredWeek, later: MeasuredWeek)? {
        guard (1...31).contains(length) else { return nil }
        let count = length * 2
        let recent: ArraySlice<MeasuredDay>
        if let firstDay {
            guard let start = days.firstIndex(where: { $0.id == firstDay }) else { return nil }
            recent = days[start...].prefix(count)
        } else {
            recent = days.suffix(count)
        }
        guard recent.count == count else { return nil }
        let format = ISO8601DateFormatter()
        var previous: Date?
        for row in recent {
            let stamp = row.id + "T00:00:00Z"
            guard let date = format.date(from: stamp), format.string(from: date) == stamp,
                  row.energyWh >= 0, previous.map({ date.timeIntervalSince($0) == 86_400 }) ?? true else { return nil }
            previous = date
        }
        guard let earlier = meterPeriod(recent.prefix(length)), let later = meterPeriod(recent.suffix(length)) else { return nil }
        return (earlier, later)
    }

    private static func meterPeriod(_ rows: ArraySlice<MeasuredDay>) -> MeasuredWeek? {
        guard let first = rows.first, let last = rows.last else { return nil }
        var sum = 0
        for row in rows {
            let (next, overflow) = sum.addingReportingOverflow(row.energyWh)
            guard !overflow else { return nil }
            sum = next
        }
        return .init(firstDay: first.id, lastDay: last.id, wattHours: sum)
    }

    public static func adjacentMeasuredWeeks(_ days: [MeasuredDay]) -> (earlier: MeasuredWeek, later: MeasuredWeek)? {
        measuredPeriods(days)
    }

    public static func duration(_ seconds: Int) -> String {
        if seconds < 60 { return "\(seconds) s" }
        let hours = seconds / 3600, minutes = (seconds % 3600) / 60
        return hours == 0 ? "\(minutes) min" : "\(hours) h \(minutes) min"
    }
}

public enum HomeEnergyOutcome: Equatable, Sendable {
    case available(HomeEnergyReport), notConnected, unavailable

    public static func parse(_ response: [String: Any]) -> Self {
        if response["status"] as? String == "not_connected", response["summary"] is NSNull { return .notConnected }
        let format = ISO8601DateFormatter()
        guard response["status"] as? String == "available", let data = response["summary"] as? [String: Any],
              let a = data["starts_at"] as? String, let b = data["ends_at"] as? String,
              let start = format.date(from: a), let end = format.date(from: b),
              let measured = data["measured_wh"] as? Int, let estimated = data["estimated_wh"] as? Int,
              let observed = data["measured_seconds"] as? Int, let inferred = data["estimated_seconds"] as? Int,
              let unknown = data["missing_seconds"] as? Int else { return .unavailable }
        let span = end.timeIntervalSince(start), maximum = 93 * 86_400
        guard span > 0, span <= Double(maximum), [observed, inferred, unknown].allSatisfy({ (0...maximum).contains($0) }),
              Double(observed + inferred + unknown) == span, measured >= 0, estimated >= 0,
              observed > 0 || measured == 0, inferred > 0 || estimated == 0 else { return .unavailable }
        var comparison: HomeEnergyReport.Comparison?
        if let comparisonData = data["comparison"] as? [String: Any], inferred == 0, unknown == 0,
           let label = comparisonData["split_at"] as? String, let split = format.date(from: label),
           let earlier = comparisonData["earlier_wh"] as? Int, let later = comparisonData["later_wh"] as? Int,
           earlier >= 0, earlier <= measured, later == measured - earlier, split.timeIntervalSince(start) == span / 2 {
            comparison = HomeEnergyReport.Comparison(split: split, earlier: earlier, later: later)
        }
        return .available(.init(start: start, end: end, measuredWh: measured, estimatedWh: estimated,
                                measuredSeconds: observed, estimatedSeconds: inferred, missingSeconds: unknown, comparison: comparison,
                                changeComparison: parseChange(data["change_comparison"], start: start, end: end, measured: measured, seconds: observed),
                                measuredDays: parseDays(data["measured_days"], start: start, end: end, measured: measured, seconds: observed),
                                devices: parseDevices(data["devices"], start: start, end: end),
                                comfort: parseComfort(data["comfort"], start: start, end: end)))
    }

    private static func parseDevices(_ value: Any?, start: Date, end: Date) -> [HomeEnergyReport.DeviceMeter] {
        guard let rows = value as? [[String: Any]], rows.count <= 8 else { return [] }
        let span = end.timeIntervalSince(start)
        var found = Set<String>()
        var output: [HomeEnergyReport.DeviceMeter] = []
        for row in rows {
            guard let id = row["id"] as? String, id.range(of: #"^[A-Za-z0-9_-]{1,40}$"#, options: .regularExpression) != nil,
                  found.insert(id).inserted,
                  let measured = row["measured_wh"] as? Int, (0...2_500_000_000_000_000).contains(measured),
                  let estimated = row["estimated_wh"] as? Int, (0...2_500_000_000_000_000).contains(estimated),
                  let observed = row["measured_seconds"] as? Int, (0...8_035_200).contains(observed),
                  let inferred = row["estimated_seconds"] as? Int, (0...8_035_200).contains(inferred),
                  let unknown = row["missing_seconds"] as? Int, (0...8_035_200).contains(unknown),
                  Double(observed + inferred + unknown) == span, (observed > 0 || measured == 0), (inferred > 0 || estimated == 0)
            else { return [] }
            let days = parseDays(row["measured_days"], start: start, end: end, measured: measured, seconds: observed)
            output.append(.init(id: id, measuredWh: measured, estimatedWh: estimated, measuredSeconds: observed,
                                estimatedSeconds: inferred, missingSeconds: unknown, days: days))
        }
        return output
    }

    private static func parseComfort(_ value: Any?, start: Date, end: Date) -> [HomeEnergyReport.ComfortReading] {
        guard let rows = value as? [[String: Any]], rows.count <= 93 else { return [] }
        let format = ISO8601DateFormatter()
        var previous: Date?
        var output: [HomeEnergyReport.ComfortReading] = []
        for row in rows {
            guard let stamp = row["observed_at"] as? String, let date = format.date(from: stamp), start <= date, date < end,
                  previous.map({ $0 < date }) ?? true,
                  let temperature = row["temperature_tenths_c"] as? Int, (-500...850).contains(temperature),
                  let humidity = row["humidity_tenths_percent"] as? Int, (0...1000).contains(humidity),
                  let quality = row["quality"] as? String, ["measured", "estimated"].contains(quality)
            else { return [] }
            previous = date
            output.append(.init(id: date, temperatureTenths: temperature, humidityTenths: humidity, measured: quality == "measured"))
        }
        return output
    }

    private static func parseDays(_ value: Any?, start: Date, end: Date, measured: Int, seconds: Int) -> [HomeEnergyReport.MeasuredDay] {
        let daySeconds = 86_400
        guard let rows = value as? [[String: Any]], rows.count <= seconds / daySeconds else { return [] }
        let format = ISO8601DateFormatter()
        var available = measured
        var previous = start.addingTimeInterval(-Double(daySeconds))
        var days: [HomeEnergyReport.MeasuredDay] = []
        for row in rows {
            guard let label = row["day"] as? String,
                  label.range(of: #"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"#, options: .regularExpression) != nil,
                  let date = format.date(from: label + "T00:00:00Z"),
                  format.string(from: date) == label + "T00:00:00Z",
                  date >= start, date.timeIntervalSince(previous) >= Double(daySeconds),
                  date.addingTimeInterval(Double(daySeconds)) <= end,
                  let wh = row["energy_wh"] as? Int, (0...available).contains(wh) else { return [] }
            available -= wh
            previous = date
            days.append(.init(id: label, energyWh: wh))
        }
        return days
    }

    private static func parseChange(_ value: Any?, start: Date, end: Date, measured: Int, seconds: Int) -> HomeEnergyReport.ChangeComparison? {
        guard let data = value as? [String: Any], let stamp = data["split_at"] as? String,
              let split = ISO8601DateFormatter().date(from: stamp), let duration = data["duration_seconds"] as? Int,
              let earlier = data["earlier_wh"] as? Int, let later = data["later_wh"] as? Int,
              duration > 0, duration <= seconds / 2, split.timeIntervalSince(start) >= Double(duration),
              end.timeIntervalSince(split) >= Double(duration), (0...measured).contains(earlier),
              (0...(measured - earlier)).contains(later) else { return nil }
        return .init(split: split, seconds: duration, earlier: earlier, later: later)
    }
}
