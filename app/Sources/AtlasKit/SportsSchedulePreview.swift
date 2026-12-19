import Foundation

public struct SportsSchedulePreview: Decodable, Sendable {
    public struct Fixture: Decodable, Identifiable, Sendable {
        public let id: String
        public let sport: String
        public let title: String
        public let competition: String
        public let status: String
        public let starts: String?
        public let zone: String?
        public let venue: String?
        public let source: String
        public let pastStart: Bool

        enum CodingKeys: String, CodingKey {
            case id, sport, title, competition, status, starts, zone, venue, source, pastStart = "past_start"
        }

        public var statusText: String {
            switch status {
            case "scheduled": return pastStart ? "Scheduled start passed; result not verified" : "Scheduled in this file"
            case "postponed": return "Postponed in this file"
            case "cancelled": return "Cancelled in this file"
            case "completed": return "Marked completed in this file"
            default: return "Unknown status"
            }
        }
    }

    public let checkedAt: String
    public let basis: String
    public let fixtures: [Fixture]
    enum CodingKeys: String, CodingKey {
        case checkedAt = "checked_at", basis, fixtures
    }
}
