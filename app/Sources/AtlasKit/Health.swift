import Foundation

/// The Health area (UI/UX specification 4.6): readings summarised by the Core from the owner's own Health records. It shows what was computed, says whether each reading was measured or estimated,
/// labels the average as rounded, and gives no advice or diagnosis.
public enum HealthPeriod: Int, CaseIterable {
    case all = 0, week = 7, month = 30, quarter = 90

    public var title: String { self == .all ? "All readings" : "Last \(rawValue) days" }
}

public struct HealthView: Equatable {
    public struct Measure: Equatable {
        public let title: String
        public let latestLine: String
        public let trendLine: String?
        public let rangeLine: String
        public let averageLine: String
        public let basisLine: String
    }

    public let measures: [Measure]
    public let basis: String
}

public enum HealthOutcome {
    private static func basisWord(_ basis: String) -> String {
        switch basis {
        case "measured": return "measured"
        case "estimated": return "estimated"
        default: return "not labelled"
        }
    }

    private static func sourceLabel(_ source: Any?) -> String {
        switch source as? String {
        case "apple_health_export": return " From an Apple Health export."
        case "owner_csv": return " From your CSV import."
        case "owner_entry": return " Entered by you."
        default: return ""
        }
    }

    private static func trendLine(_ trend: [String: Any]?, unit: String) -> String? {
        switch trend?["state"] as? String {
        case "insufficient_dates":
            return "Not enough recorded dates to compare readings over time."
        case "ambiguous":
            return "Atlas didn’t calculate a change: one of the endpoint dates has conflicting readings."
        case "recorded_change":
            guard let first = trend?["first"] as? [String: Any], let date = first["date"] as? String,
                  let value = first["value"] as? String, let basis = first["basis"] as? String,
                  let change = trend?["change"] as? String else { return nil }
            return "Earliest: \(value) \(unit) on \(date) (\(basisWord(basis))).\(sourceLabel(first["source"])) Change to latest: \(change) \(unit)."
        default:
            return nil
        }
    }

    public static func from(_ response: [String: Any], requested: HealthPeriod = .all) -> LoadState<HealthView> {
        let state = response["state"] as? String ?? ""
        let period = response["period"] as? [String: String]
        let dates: String
        if let start = period?["from"], let end = period?["through"], start.count == 10, end.count == 10, start <= end {
            dates = "Recorded dates \(start) through \(end), inclusive (UTC for readings with a time). "
        } else if requested != .all && state != "denied" {
            return .unavailable(.unknownState)
        } else { dates = "" }
        switch state {
        case "denied": return .denied("Health is off. Turn it on in Settings and Atlas will show your readings, summarised on this Mac.")
        case "empty": return .empty
        case "ready":
            let rows = response["measures"] as? [[String: Any]] ?? []
            let measures = rows.compactMap { row -> HealthView.Measure? in
                guard let name = row["measure"] as? String, let unit = row["unit"] as? String, let count = row["count"] as? Int,
                      let latest = row["latest"] as? [String: Any], let date = latest["date"] as? String, let value = latest["value"] as? String,
                      let minimum = row["minimum"] as? String, let maximum = row["maximum"] as? String, let average = row["average"] as? String else { return nil }
                let basis = basisWord(latest["basis"] as? String ?? "")
                let origin = sourceLabel(latest["source"])
                let bases = row["bases"] as? [String: Any] ?? [:]
                let parts = ["measured", "estimated", "unlabelled"].compactMap { key -> String? in
                    let n = bases[key] as? Int ?? 0
                    return n > 0 ? "\(n) \(key == "unlabelled" ? "not labelled" : key)" : nil
                }
                return HealthView.Measure(
                    title: name.prefix(1).uppercased() + name.dropFirst(),
                    latestLine: "Latest: \(value) \(unit) on \(date) (\(basis)).\(origin)",
                    trendLine: trendLine(row["trend"] as? [String: Any], unit: unit),
                    rangeLine: "Lowest \(minimum) \(unit), highest \(maximum) \(unit), from \(count) \(count == 1 ? "reading" : "readings").",
                    averageLine: "Average \(average) \(unit) (rounded).",
                    basisLine: parts.joined(separator: ", ")
                )
            }
            if measures.isEmpty { return .unavailable(.unknownState) }
            let view = HealthView(measures: measures, basis: dates + "Added up by Atlas on this Mac from your own readings. Units are never converted. This is not medical advice.")
            if let omitted = response["omitted_groups"] as? Int, omitted > 0 {
                return .partial(view, note: "Only the first 50 measure-and-unit groups are shown. \(omitted) more aren’t displayed. Try a shorter period.")
            }
            return .loaded(view)
        default: return .unavailable(.unknownState)
        }
    }
}

public struct WellnessPlan: Sendable, Equatable {
    public let revision: Int
    public var meals: String
    public var fitness: String

    public var valid: Bool { Self.validText(meals) && Self.validText(fitness) }

    public static func validText(_ text: String) -> Bool {
        text.utf8.count <= 8_192 && text.unicodeScalars.count <= 4_000 && !text.utf8.contains(0)
    }

    public enum Prompts {
        case meals, movement

        fileprivate var text: String {
            switch self {
            case .meals:
                return ["Meal schedule:", "Dietary restrictions and ingredients to check:",
                        "Meals I intend to make:", "Shopping and preparation:", "What I’ll review next week:"].joined(separator: "\n\n")
            case .movement:
                return ["Days and times:", "Activities I’ve chosen:", "Limits or advice I already follow:",
                        "Alternative if the plan changes:", "What I’ll review next week:"].joined(separator: "\n\n")
            }
        }
    }

    /// Starts a draft only in an empty field. Never prescribes food, exercises or targets.
    public mutating func addPrompts(_ kind: Prompts) {
        switch kind {
        case .meals where meals.isEmpty: meals = kind.text
        case .movement where fitness.isEmpty: fitness = kind.text
        default: break
        }
    }

    static func decode(_ object: [String: Any]) throws -> Self {
        guard let revision = object["revision"] as? Int, (0...2_147_483_647).contains(revision),
              let meals = object["meals"] as? String, let fitness = object["fitness"] as? String,
              validText(meals), validText(fitness) else { throw AtlasError.core(code: "internal_error") }
        return Self(revision: revision, meals: meals, fitness: fitness)
    }
}

public struct AppleHealthImportReceipt: Decodable, Sendable {
    public let imported: Int
    public let duplicates: Int
    public let skipped: Int
    public let omitted: Omissions

    public struct Omissions: Decodable, Sendable {
        public let outsidePeriod: Int
        public let unsupported: Int
        public let unreadable: Int

        enum CodingKeys: String, CodingKey {
            case outsidePeriod = "outside_period"
            case unsupported, unreadable
        }
    }
}
