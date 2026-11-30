import Foundation

public struct BriefingSchedule: Hashable, Sendable {
    public enum Cadence: String, CaseIterable, Sendable {
        case daily, weekdays, weekly

        public var label: String {
            switch self {
            case .daily: return "Daily"
            case .weekdays: return "Weekdays"
            case .weekly: return "Weekly"
            }
        }
    }

    public let cadence: Cadence
    public let hour: Int
    public let minute: Int
    public let weekday: Int?

    public init?(cadence: Cadence, hour: Int, minute: Int, weekday: Int?) {
        guard (0...23).contains(hour), (0...59).contains(minute) else { return nil }
        if cadence == .weekly {
            guard let weekday, (0...6).contains(weekday) else { return nil }
        } else if weekday != nil {
            return nil
        }
        self.cadence = cadence
        self.hour = hour
        self.minute = minute
        self.weekday = weekday
    }

    var requestBody: [String: Any] {
        ["cadence": cadence.rawValue, "hour": hour, "minute": minute, "weekday": weekday as Any? ?? NSNull()]
    }
}

public struct BriefingScheduleStatus: Sendable {
    public let schedule: BriefingSchedule?
    public let nextAt: Date?

    init(response: [String: Any]) throws {
        let invalidResponse = AtlasError.core(code: "internal_error")
        if response["schedule"] is NSNull {
            schedule = nil
        } else if let fields = response["schedule"] as? [String: Any],
                  let cadenceName = fields["cadence"] as? String,
                  let cadence = BriefingSchedule.Cadence(rawValue: cadenceName),
                  let hour = fields["hour"] as? Int, let minute = fields["minute"] as? Int,
                  fields["weekday"] is NSNull || fields["weekday"] is Int,
                  let decoded = BriefingSchedule(cadence: cadence, hour: hour, minute: minute, weekday: fields["weekday"] as? Int) {
            schedule = decoded
        } else {
            throw invalidResponse
        }
        if response["next_at"] is NSNull {
            nextAt = nil
        } else if let timestamp = response["next_at"] as? String, let date = ISO8601DateFormatter().date(from: timestamp) {
            nextAt = date
        } else {
            throw invalidResponse
        }
    }
}
