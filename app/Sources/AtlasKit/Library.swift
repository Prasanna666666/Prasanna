import Foundation

/// The Library surface (UI/UX specification 4.5): search across what the owner enabled, with an honest difference between "no match", "not read yet" and "not allowed".
public struct LibraryResult: Identifiable, Equatable {
    public let id: String
    public let sourceType: String
    public let kind: String  // the source type in plain words
    public let title: String
    public let excerpt: String
    public let place: String  // where in the source, in human words
}

public struct LibraryPage: Equatable {
    public let results: [LibraryResult]
    public let coverageLine: String?
    public var types: [String] { Array(Set(results.map { $0.sourceType })).sorted() }
}

public enum LibrarySort: String, CaseIterable {
    case bestMatch = "Best match"
    case title = "Title"

    /// Explicit, stable ordering: best match keeps the Core's order; title is alphabetical with the Core's order breaking ties.
    public func apply(_ results: [LibraryResult]) -> [LibraryResult] {
        switch self {
        case .bestMatch: return results
        case .title:
            return results.enumerated().sorted { a, b in
                let order = a.element.title.localizedCaseInsensitiveCompare(b.element.title)
                return order == .orderedSame ? a.offset < b.offset : order == .orderedAscending
            }.map { $0.element }
        }
    }
}

public enum LibraryOutcome {
    /// Turns the Core's answer into a state the screen can always show. An unknown state fails safe into an "unavailable" notice.
    public static func from(_ response: [String: Any], catalogue c: Catalogue = .shared) -> LoadState<LibraryPage> {
        let state = response["state"] as? String ?? ""
        let coverage = response["coverage"] as? [[String: Any]] ?? []
        let base = coverageLine(coverage, c)
        let limit = response["ranked_shortlist"] as? Bool == true
            ? "Showing the best matches, not every match. Narrow the query to see more specific results." : nil
        let merged = [base, limit].compactMap { $0 }.joined(separator: " ")
        let line: String? = merged.isEmpty ? nil : merged
        let results: [LibraryResult] = (response["results"] as? [[String: Any]] ?? []).compactMap { r in
            guard let id = r["source_id"] as? String, let type = r["source_type"] as? String else { return nil }
            var place = c.locatorKinds[r["locator_kind"] as? String ?? ""] ?? c.locatorKinds["span_only"] ?? ""
            if let locator = r["locator"] as? [String: Any], let kind = locator["kind"] as? String, kind == r["locator_kind"] as? String {
                place = SearchOnlyView.place(locator)
            } else if place.contains("{") {
                place = c.locatorKinds["span_only"] ?? ""
            }
            return LibraryResult(id: id, sourceType: type, kind: c.sourceKinds[type] ?? type, title: (r["title"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (c.sourceKinds[type] ?? type), excerpt: r["excerpt"] as? String ?? "", place: place)
        }
        let page = LibraryPage(results: results, coverageLine: line)
        switch state {
        case "results": return .loaded(page)
        case "no_results": return .empty
        case "partial": return .partial(page, note: ["Atlas could not search everything in scope.", line].compactMap { $0 }.joined(separator: " "))
        case "partial_no_results":
            return .partial(page, note: ["No matches in what Atlas could search. The search was incomplete.", line].compactMap { $0 }.joined(separator: " "))
        case "denied": return .denied("Atlas is not allowed to search that. Turn on a source in Settings.")
        default: return .unavailable(.unknownState)
        }
    }

    static func coverageLine(_ coverage: [[String: Any]], _ c: Catalogue) -> String? {
        let parts: [String] = coverage.compactMap { entry in
            guard let type = entry["source_type"] as? String, let total = entry["total"] as? Int, let searched = entry["searched"] as? Int else { return nil }
            let label = c.sourceKinds[type] ?? type
            if entry["coverage_limited"] as? Bool == true {
                let count = "\(label): read \(searched) of \(total) found in the accessible range."
                if type == "calendar", let window = IndexStatusLine.calendarWindow(entry["coverage_window"] as? [String: String]) {
                    return count + " " + window
                }
                if type == "documents", let cap = entry["listing_limit"] as? Int, cap > 0 {
                    return count + " " + IndexStatusLine.folderLimit(cap)
                }
                return count + " Atlas did not read the full source."
            }
            if (entry["complete"] as? Bool) == false {
                if total == 0 { return "\(label): coverage unavailable." }
                return "\(label): fully read \(searched) of \(total)."
            }
            return "\(label): read \(searched) of \(total)."
        }
        return parts.isEmpty ? nil : parts.joined(separator: " ")
    }
}
