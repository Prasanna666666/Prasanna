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

    public enum Area: String, CaseIterable, Hashable, Sendable {
        case attention, deadlines, travel, changes, weather
        case plannedBills = "planned_bills"
        case unusualExpenses = "unusual_expenses"
        case travelUpdates = "travel_updates"

        case priorityMail = "priority_mail"
        case connectedWeather = "connected_weather"
        case connectedTravel = "connected_travel_updates"

        public static let localChoices: [Area] = [.attention, .deadlines, .travel, .unusualExpenses, .changes, .plannedBills]
        public static let choices: [Area] = localChoices + [Area.priorityMail, .connectedWeather, .connectedTravel]

        public var label: String {
            switch self {
            case .attention: return "Things that need attention"
            case .deadlines: return "Deadlines and events"
            case .travel: return "Upcoming travel"
            case .changes: return "Changes in your sources"
            case .weather: return "Weather"
            case .unusualExpenses: return "Unusual expenses"
            case .travelUpdates: return "Travel updates"
            case .plannedBills: return "Planned bills to review"
            case .priorityMail: return "Email you marked for a briefing"
            case .connectedWeather: return "Weather from a connected service"
            case .connectedTravel: return "Changes from a connected travel service"
            }
        }
    }

    public let areas: Set<Area>?
    public let cadence: Cadence
    public let hour: Int
    public let minute: Int
    public let weekday: Int?

    public init?(cadence: Cadence, hour: Int, minute: Int, weekday: Int?, areas: Set<Area>? = nil) {
        guard (0...23).contains(hour), (0...59).contains(minute), areas?.isEmpty != true else { return nil }
        if cadence == .weekly {
            guard let weekday, (0...6).contains(weekday) else { return nil }
        } else if weekday != nil {
            return nil
        }
        self.cadence = cadence
        self.hour = hour
        self.minute = minute
        self.weekday = weekday
        self.areas = areas
    }

    var requestBody: [String: Any] {
        var body: [String: Any] = ["cadence": cadence.rawValue, "hour": hour, "minute": minute, "weekday": weekday as Any? ?? NSNull()]
        if let areas { body["areas"] = Area.allCases.filter { areas.contains($0) }.map(\.rawValue) }
        return body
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
                  fields["areas"] == nil || fields["areas"] is [String] {
            let raw = fields["areas"] as? [String]
            let areas = raw.map { Set($0.compactMap(BriefingSchedule.Area.init(rawValue:))) }
            guard raw?.count == areas?.count,
                  let decoded = BriefingSchedule(cadence: cadence, hour: hour, minute: minute, weekday: fields["weekday"] as? Int, areas: areas)
            else { throw invalidResponse }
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
