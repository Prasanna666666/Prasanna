import Foundation

/// The owner's review (Home): the Core's orchestrator over fixed code agents for calendar, finance and health. Each area says what it found, or plainly that it is off, empty or not offered. Nothing here
/// computes anything; the text and figures are the Core's.
public struct ReviewView: Equatable {
    public struct Section: Equatable, Identifiable {
        public let id: String
        public let title: String
        public let summary: String
        public let needsAction: Bool  // an area that is off: the owner can turn it on
        public let taskID: String?  // highlights: the task whose verified, cited answer is shown below
    }

    public let sections: [Section]
    public let note: String?
}

public enum ReviewOutcome {
    private static func title(_ area: String) -> String {
        switch area {
        case "calendar": return "Calendar"
        case "highlights": return "Highlights"
        default: return SourceNames.title(area)
        }
    }

    public static func from(_ response: [String: Any]) -> LoadState<ReviewView> {
        guard let status = response["status"] as? String, let rows = response["sections"] as? [[String: Any]] else { return .unavailable(.unknownState) }
        var sections = rows.compactMap { row -> ReviewView.Section? in
            guard let area = row["area"] as? String, let state = row["state"] as? String, let summary = row["summary"] as? String else { return nil }
            return ReviewView.Section(id: area, title: title(area), summary: summary, needsAction: state == "denied" && area != "highlights" && area != "calendar", taskID: row["task_id"] as? String)
        }
        let known = ["calendar", "finance", "health", "highlights"]
        let reported = response["tasks"] as? [[String: Any]] ?? []
        let interruptions: [String: String] = [
            "expired": "This part ran out of time. Run the review again to try it.",
            "failed": "Atlas couldn’t finish this part. Nothing from it is shown.",
            "cancelled": "This part was stopped before it finished.",
            "skipped": "Atlas didn’t start this part because an earlier step didn’t finish.",
        ]
        for task in reported {
            guard let area = task["task"] as? String, known.contains(area), !sections.contains(where: { $0.id == area }),
                  let state = task["state"] as? String, let summary = interruptions[state] else { continue }
            sections.append(.init(id: area, title: title(area), summary: summary, needsAction: false, taskID: nil))
        }
        if sections.isEmpty { return .unavailable(.unknownState) }
        let notes = [
            "expired": "The review ran out of time. It only shows the parts that finished.",
            "failed": "Atlas couldn’t finish the review. You can run it again.",
            "cancelled": "The review stopped. Results from unfinished parts are not shown.",
        ]
        let outcomeNote: String? = status == "completed" ? nil : notes[status] ?? "Part of the review could not be completed, so it may be missing something."
        let checked = SpecialistChecks.from(response["specialist_checks"])?.line
        let lines = [outcomeNote, checked].compactMap { $0 }
        let note = lines.isEmpty ? nil : lines.joined(separator: " ")
        return .loaded(ReviewView(sections: sections, note: note))
    }
}
