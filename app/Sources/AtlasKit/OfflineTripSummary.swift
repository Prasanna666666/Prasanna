import CryptoKit
import Foundation

/// A deliberate, plain-text extract of one planned trip, not a reservation or live provider claim.
public enum OfflineTripSummary {
    public static func render(_ trip: OwnRecord, includePacking: Bool) -> String? {
        guard trip.fields["journey_status"].map({ $0 == JourneyStatus.planned.rawValue }) ?? true,
              let start = endpoint("starts", in: trip) else { return nil }
        let end = endpoint("ends", in: trip)
        if let rawEnd = trip.fields["ends"], !rawEnd.isEmpty {
            guard let end, end.instant > start.instant else { return nil }
        }
        let title = safeLine(trip.title, max: 160)
        guard !title.isEmpty else { return nil }
        var lines = ["ATLAS · OFFLINE TRIP PLAN", title, "", "Starts: " + start.label]
        lines.append("Ends: " + (end?.label ?? "Not entered"))
        lines.append("")
        lines.append("Preparation (your checklist, not independently verified):")
        lines += TripPreparation.allCases.map { ($0.isChecked(in: trip) ? "[x] " : "[ ] ") + $0.label }
        if includePacking {
            lines += ["", "Packing (your checklist):"]
            let items = TripPacking.items(in: trip).prefix(TripPacking.maxItems)
            lines += items.map { ($0.packed ? "[x] " : "[ ] ") + safeLine($0.name, max: 80) }
            if items.isEmpty { lines.append("No packing items entered.") }
        }
        lines += ["", "Saved from your Atlas plan. This is not a ticket, a booking confirmation, or current entry advice."]
        return lines.joined(separator: "\n") + "\n"
    }

    /// One tentative, non-blocking local calendar entry. It never writes to a calendar or invites anyone.
    public static func calendarFile(_ trip: OwnRecord, includeTitle: Bool = false, now: Date = Date()) -> String? {
        guard trip.fields["journey_status"].map({ $0 == JourneyStatus.planned.rawValue }) ?? true,
              let start = endpoint("starts", in: trip) else { return nil }
        let end = endpoint("ends", in: trip)
        if let rawEnd = trip.fields["ends"], !rawEnd.isEmpty {
            guard let end, end.instant > start.instant else { return nil }
        }
        let title = includeTitle ? safeLine(trip.title, max: 160) : "Planned trip"
        guard !title.isEmpty else { return nil }
        return calendarDraft(title: title, start: start.instant, end: end?.instant, identity: "atlas-trip:" + trip.id, product: "Offline Trip Plan", now: now)
    }

    /// Export only one explicitly chosen slot; the title is absent unless the owner chose it.
    public static func calendarBlockFile(start: Date, end: Date, title: String? = nil, now: Date = Date()) -> String? {
        guard start.timeIntervalSinceReferenceDate.isFinite, end.timeIntervalSinceReferenceDate.isFinite,
              now.timeIntervalSinceReferenceDate.isFinite, start < end else { return nil }
        let label = title.map { safeLine($0, max: 100) } ?? "Tentative Atlas block"
        guard !label.isEmpty else { return nil }
        let identity = "atlas-calendar-block:\(start.timeIntervalSince1970):\(end.timeIntervalSince1970)"
        return calendarDraft(title: label, start: start, end: end, identity: identity, product: "Tentative Calendar Block", now: now)
    }

    private static func calendarDraft(title: String, start: Date, end: Date?, identity: String, product: String, now: Date) -> String {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        let fingerprint = SHA256.hash(data: Data(identity.utf8)).map { String(format: "%02x", $0) }.joined()
        var lines = [
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Atlas//" + product + "//EN", "BEGIN:VEVENT",
            "UID:" + fingerprint + "@atlas.invalid",
            "DTSTAMP:" + formatter.string(from: now), "DTSTART:" + formatter.string(from: start)
        ]
        if let end { lines.append("DTEND:" + formatter.string(from: end)) }
        lines += [
            "SUMMARY:" + escapedCalendarText(title), "CLASS:PRIVATE", "STATUS:TENTATIVE", "TRANSP:TRANSPARENT",
            "END:VEVENT", "END:VCALENDAR"
        ]
        return lines.map(foldCalendarLine).joined(separator: "\r\n") + "\r\n"
    }

    private static func escapedCalendarText(_ value: String) -> String {
        value.replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: ",", with: "\\,")
            .replacingOccurrences(of: ";", with: "\\;")
    }

    /// Fold at UTF-8 scalar boundaries with the continuation space counted in the next physical line.
    private static func foldCalendarLine(_ line: String) -> String {
        var result = ""
        var bytes = 0
        for scalar in line.unicodeScalars {
            let width = String(scalar).utf8.count
            if bytes + width > 75 {
                result += "\r\n "
                bytes = 1
            }
            result.append(String(scalar))
            bytes += width
        }
        return result
    }

    private static func endpoint(_ part: String, in trip: OwnRecord) -> (instant: Date, label: String)? {
        guard let raw = trip.fields[part], let instant = ISO8601DateFormatter().date(from: raw),
              let label = ScheduledTimeLabel.saved(raw, zone: trip.fields[part + "_zone"]), !label.isEmpty else { return nil }
        return (instant, safeLine(label, max: 160))
    }

    private static func safeLine(_ value: String, max: Int) -> String {
        let cleaned = value.unicodeScalars.filter {
            !CharacterSet.controlCharacters.contains($0) && !CharacterSet.newlines.contains($0)
        }
        return String(cleaned.map(String.init).joined().trimmingCharacters(in: .whitespaces).prefix(max))
    }
}
