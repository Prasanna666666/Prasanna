import Foundation

/// A snapshot of owner-entered preparation, not confirmation of arrangements.
public struct TripReadiness: Equatable, Identifiable {
    public let id: String
    public let title: String
    public let departure: Date
    public let departureLabel: String
    public let remaining: [String]
    public let unpacked: Int
    public let packingCount: Int

    public struct Overlap: Equatable, Identifiable {
        public let id: String
        public let title: String
        public let departureLabel: String
        public let endLabel: String
    }

    /// Missing or invalid end dates never imply free time. This compares saved plans, not calendars.
    public static func overlaps(for id: String, among records: [OwnRecord]) -> [Overlap] {
        let intervals = records.compactMap(interval)
        guard let trip = intervals.first(where: { $0.overlap.id == id }) else { return [] }
        var seen = Set<String>()
        return intervals.sorted { ($0.start, $0.overlap.id) < ($1.start, $1.overlap.id) }.compactMap { other in
            guard other.overlap.id != id, other.start < trip.end, trip.start < other.end,
                  seen.insert(other.overlap.id).inserted else { return nil }
            return other.overlap
        }
    }

    private static func interval(_ record: OwnRecord) -> (start: Date, end: Date, overlap: Overlap)? {
        let formatter = ISO8601DateFormatter()
        guard record.fields["journey_status"].map({ $0 == JourneyStatus.planned.rawValue }) ?? true,
              let rawStart = record.fields["starts"], let start = formatter.date(from: rawStart),
              let rawEnd = record.fields["ends"], let end = formatter.date(from: rawEnd), start < end,
              let departureLabel = ScheduledTimeLabel.saved(rawStart, zone: record.fields["starts_zone"]),
              let endLabel = ScheduledTimeLabel.saved(rawEnd, zone: record.fields["ends_zone"]) else { return nil }
        return (start, end, Overlap(id: record.id, title: record.title, departureLabel: departureLabel, endLabel: endLabel))
    }

    public static func upcoming(_ records: [OwnRecord], now: Date) -> [Self] {
        let formatter = ISO8601DateFormatter()
        return records.compactMap { record -> Self? in
            guard record.fields["journey_status"].map({ $0 == JourneyStatus.planned.rawValue }) ?? true, let raw = record.fields["starts"],
                  let start = formatter.date(from: raw), start >= now,
                  let label = ScheduledTimeLabel.saved(raw, zone: record.fields["starts_zone"]) else { return nil }
            let packing = TripPacking.items(in: record)
            return Self(id: record.id, title: record.title, departure: start, departureLabel: label,
                        remaining: TripPreparation.allCases.filter { !$0.isChecked(in: record) }.map(\.subject),
                        unpacked: packing.filter { !$0.packed }.count, packingCount: packing.count)
        }.sorted { ($0.departure, $0.id) < ($1.departure, $1.id) }
    }
}
