import Foundation

public struct CalendarWindows: Decodable, Sendable {
    public struct Slot: Decodable, Equatable, Identifiable, Sendable {
        let starts: String
        let ends: String
        public var id: String { starts + "/" + ends }

        public var dates: (start: Date, end: Date)? {
            let iso = ISO8601DateFormatter()
            guard let start = iso.date(from: starts), let end = iso.date(from: ends), start < end else { return nil }
            return (start, end)
        }
    }

    public let state: String
    public let basis: String
    public let windows: [Slot]
    public let more: Bool
}

public struct LocalCalendarTargets: Decodable, Equatable, Sendable {
    public struct Target: Decodable, Equatable, Identifiable, Sendable {
        public let id: String
        public let label: String
    }

    public let grant: String
    public let calendars: [Target]

    public static func parse(_ raw: [String: Any]) -> Self? {
        guard let data = try? JSONSerialization.data(withJSONObject: raw),
              let output = try? JSONDecoder().decode(Self.self, from: data),
              output.grant.range(of: #"\A[A-Za-z0-9._:/-]{1,200}\z"#, options: .regularExpression) != nil,
              output.calendars.count <= 12, Set(output.calendars.map(\.id)).count == output.calendars.count,
              output.calendars.allSatisfy({ (1...100).contains($0.label.unicodeScalars.count)
                  && $0.id.range(of: #"\A[A-Za-z0-9._:/-]{1,200}\z"#, options: .regularExpression) != nil }) else { return nil }
        return output
    }
}
