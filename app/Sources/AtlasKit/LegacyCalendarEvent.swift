import Foundation

/// A verified local copy of one exact archived event. Never creates attendees or a connected-calendar write.
public struct LegacyCalendarEvent: Decodable, Equatable, Sendable {
    public let id: Int
    public let digest: String
    public let title: String
    public let starts: String
    public let ends: String
    public let group: String

    enum CodingKeys: String, CodingKey {
        case id, title, starts, ends, group
        case digest = "database_sha256"
    }

    public static func verified(status: Int32, data: Data, expecting item: Self) -> Self? {
        guard status == 0, (1...2048).contains(data.count),
              let event = try? JSONDecoder().decode(Self.self, from: data), event == item else { return nil }
        return event
    }

    public var copyPayload: [String: Any] {
        let category = group == "sports" ? "Sports" : "Events"
        return ["id": "legacy-event-" + digest + "-" + String(id), "date": starts, "title": title,
                "fields": ["starts": starts, "ends": ends, "note": "From legacy Finance · \(category) · event \(id)"]]
    }

    public static func reviewedRow(_ page: LegacyVaultPage, row: Int) -> Self? {
        guard page.kind == .finance, page.table == "events", page.fieldsNotShown == 0, page.rows.indices.contains(row),
              page.digest.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil else { return nil }
        let needed = ["id", "name", "starts", "ends", "main", "confirmed"]
        var values: [String: String] = [:]
        for field in needed {
            guard let column = page.columns.firstIndex(of: field), page.rows[row].indices.contains(column),
                  !page.rows[row][column].partial, let value = page.rows[row][column].text else { return nil }
            values[field] = value
        }
        let pattern = #"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:[0-9]{2})\z"#
        let parser = ISO8601DateFormatter()
        guard let raw = values["id"], let id = Int(raw), id > 0, String(id) == raw, values["confirmed"] == "1",
              let group = values["main"], group == "events" || group == "sports",
              let title = values["name"], (1...120).contains(title.unicodeScalars.count),
              title == title.trimmingCharacters(in: .whitespacesAndNewlines),
              !title.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
              let starts = values["starts"], starts.range(of: pattern, options: .regularExpression) != nil,
              let ends = values["ends"], ends.range(of: pattern, options: .regularExpression) != nil,
              !starts.hasSuffix("-00:00"), !ends.hasSuffix("-00:00"),
              let start = parser.date(from: starts), let end = parser.date(from: ends), end > start else { return nil }
        return Self(id: id, digest: page.digest, title: title, starts: starts, ends: ends, group: group)
    }
}
