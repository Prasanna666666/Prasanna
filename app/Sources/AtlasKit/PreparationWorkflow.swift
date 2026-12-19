import Foundation

/// One reviewed workflow writes only a Calendar record, Notes record, and optional self-follow-up in Atlas.
public struct PreparationWorkflow: Sendable, Equatable {
    public enum Recipe: String, Hashable, Sendable {
        case event, trip
        public var areaLabel: String { self == .trip ? "Travel plan" : "Calendar entry" }
    }
    public let recipe: Recipe
    public let title: String
    public let note: String
    public let start: Date
    public let end: Date
    public let followUpOn: String?
    private let key: String

    public static func canReview(title: String, note: String, start: Date, end: Date) -> Bool {
        (1...120).contains(title.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count) &&
        (1...2000).contains(note.trimmingCharacters(in: .whitespacesAndNewlines).unicodeScalars.count) &&
        end.timeIntervalSince(start) >= 60
    }

    public init?(title: String, note: String, start: Date, end: Date, followUpOn: String? = nil, recipe: Recipe = .event) {
        guard Self.canReview(title: title, note: note, start: start, end: end) else { return nil }
        self.recipe = recipe
        self.title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        self.note = note.trimmingCharacters(in: .whitespacesAndNewlines)
        self.start = start
        self.end = end
        if let followUpOn {
            let day = ISO8601DateFormatter()
            let stamp = followUpOn + "T00:00:00Z"
            guard followUpOn.count == 10, let parsed = day.date(from: stamp), day.string(from: parsed) == stamp else { return nil }
        }
        self.followUpOn = followUpOn
        key = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    }

    public var stopBody: [String: String] { ["request_key": key] }

    public enum StopResult: String, Sendable {
        case requested, unconfirmed
        case notRunning = "not_running"

        public var message: String {
            switch self {
            case .requested: return "Stop requested. Waiting to see what was saved or reversed."
            case .notRunning: return "Atlas couldn’t find a running save to stop. Wait for the save result."
            case .unconfirmed: return "Atlas couldn’t confirm Stop. Check the save result or Activity before trying again."
            }
        }
    }

    public var body: [String: String] {
        let clock = ISO8601DateFormatter()
        var request = ["request_key": key, "title": title, "note": note, "starts": clock.string(from: start), "ends": clock.string(from: end)]
        request["follow_up_on"] = followUpOn
        if recipe != .event { request["recipe"] = recipe.rawValue }
        return request
    }

    static let baseActions = ["calendar.create", "notes.create"]
    var expectedActions: [String] {
        let actions = recipe == .trip ? ["travel.create", "notes.create"] : Self.baseActions
        return followUpOn == nil ? actions : actions + ["commitments.create"]
    }

    public enum Result: Sendable {
        case saved, refused, reversed, needsReview, unconfirmed, changed
        case partial(PartialReport)

        public struct PartialReport: Sendable, Equatable {
            public let reversed: [String]
            public let notConfirmedReversed: [String]
            public let outcomeUnknown: [String]

            public static func name(_ action: String) -> String {
                switch action {
                case "calendar.create": return "Calendar entry"
                case "travel.create": return "Travel plan"
                case "notes.create": return "Note"
                case "commitments.create": return "Self-follow-up"
                default: return "Record"
                }
            }
        }

        static func parse(_ object: [String: Any], expected: [String] = PreparationWorkflow.baseActions) -> Self {
            guard let status = object["status"] as? String,
                  let confirmed = object["confirmed"] as? [String],
                  let reversed = object["reversed"] as? [String],
                  let unreversed = object["unreversed"] as? [String],
                  let uncertain = object["uncertain"] as? [String] else { return .unconfirmed }
            let planned = Set(expected)
            let returned = confirmed + reversed + unreversed + uncertain
            guard returned.allSatisfy(planned.contains),
                  [confirmed, reversed, unreversed, uncertain].allSatisfy({ Set($0).count == $0.count }),
                  Set(reversed).isSubset(of: Set(confirmed)), Set(unreversed).isSubset(of: Set(confirmed)),
                  Set(reversed).isDisjoint(with: unreversed), Set(uncertain).isDisjoint(with: confirmed)
            else { return .unconfirmed }
            switch status {
            case "completed" where confirmed == expected && reversed.isEmpty && unreversed.isEmpty && uncertain.isEmpty:
                return .saved
            case "failed_rolled_back", "cancelled":
                if confirmed == Array(expected.prefix(confirmed.count)) && unreversed.isEmpty && uncertain.isEmpty
                    && confirmed.reversed().elementsEqual(reversed) { return .reversed }
                guard !reversed.isEmpty || !unreversed.isEmpty || !uncertain.isEmpty else { return .needsReview }
                return .partial(.init(reversed: reversed, notConfirmedReversed: unreversed, outcomeUnknown: uncertain))
            case "refused" where object["code"] as? String == "workflow_step_undone" && returned.isEmpty:
                return .changed
            case "refused" where object["code"] as? String == "workflow_running":
                return .unconfirmed
            case "refused" where confirmed.isEmpty && reversed.isEmpty && unreversed.isEmpty && uncertain.isEmpty:
                return .refused
            case "failed_partial":
                guard !reversed.isEmpty || !unreversed.isEmpty || !uncertain.isEmpty else { return .needsReview }
                return .partial(.init(reversed: reversed, notConfirmedReversed: unreversed, outcomeUnknown: uncertain))
            case "needs_approval":
                return .needsReview
            default:
                return .unconfirmed
            }
        }
    }
}
