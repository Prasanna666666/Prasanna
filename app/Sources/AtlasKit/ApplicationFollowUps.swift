import Foundation

public enum ApplicationFollowUps {
    public enum Timing: Equatable, Sendable {
        case overdue, today, upcoming
    }

    public struct Row: Identifiable, Equatable {
        public let record: OwnRecord
        public let date: String
        public let timing: Timing
        public var id: String { record.id }
    }

    /// Private planner only. This neither starts a reminder nor contacts an employer.
    public static func due(_ records: [OwnRecord], now: Date, zone: TimeZone) -> [Row] {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = zone
        formatter.dateFormat = "yyyy-MM-dd"
        formatter.isLenient = false
        let today = formatter.string(from: now)
        return records.compactMap { record -> Row? in
            let stage = ApplicationStage.of(record)
            guard stage != .project, stage != .closed, record.fields["status"] != "resolved",
                  let date = record.fields["due_on"], date.count == 10,
                  let day = formatter.date(from: date), formatter.string(from: day) == date else { return nil }
            let timing: Timing = date < today ? .overdue : date == today ? .today : .upcoming
            return Row(record: record, date: date, timing: timing)
        }.sorted {
            if $0.date != $1.date { return $0.date < $1.date }
            return $0.id < $1.id
        }
    }
}
