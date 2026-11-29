import Foundation

/// UC-007 Why Atlas believes it: the inspector for one citation of an answer, from the signed API 1.1 `GET /v1/tasks/{id}/citations/{index}` (a `PassageText`). The Core sends the cited
/// passage, where it is in its source, which version of the source it is and why the answer rests on it, all computed by code; this turns them into plain words and never shows a code,
/// a hash in full or a field name with an underscore.
public protocol CitationClient: AnyObject {
    func citation(_ taskID: String, index: Int) throws -> [String: Any]
}

extension CoreClient: CitationClient {}

public struct CitationInspection: Equatable {
    public let text: String
    public let source: String
    public let place: String
    public let version: String
    public let fingerprint: String
    public let checks: [String]
    public let summary: String
}

public enum CitationInspector {
    /// Where the passage is, from the Core's `location`.
    public static func place(_ location: [String: Any]) -> String {
        let number = { (key: String) -> String in (location[key] as? Int).map { String($0) } ?? "" }
        switch location["kind"] as? String {
        case "page": return "Page \(number("page"))"
        case "paragraph": return "Paragraph \(number("paragraph"))"
        case "section": return "Section \(number("section"))"
        case "message_text": return "Message text"
        case "message_details": return "Message details (sender, date, subject)"
        case "earlier_message": return "Earlier in the conversation"
        case "attachment": return (location["page"] as? Int).map { "Attachment, page \($0)" } ?? "Attachment"
        case "sheet_cell": return "Sheet \(number("sheet")), cell \((location["cell"] as? String) ?? "")"
        case "record_fields":
            let fields = (location["fields"] as? [String] ?? []).map { $0.replacingOccurrences(of: "_", with: " ") }
            return fields.isEmpty ? "The record" : "The record's " + listing(fields)
        case "whole_source": return "The whole source"
        default: return "In the source"
        }
    }

    /// Which version, from the Core's `version`: when it was made, in plain words, in UTC.
    public static func version(_ version: [String: Any]) -> String {
        guard let raw = version["dated"] as? String, let date = ISO8601DateFormatter().date(from: raw) else { return "Atlas does not know when this version was made." }
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_GB")
        format.timeZone = TimeZone(identifier: "UTC")
        format.dateFormat = "d MMMM yyyy, HH:mm 'UTC'"
        let when = format.string(from: date)
        switch version["dated_kind"] as? String {
        case "file_modified": return "The file as it was on \(when)."
        case "message_date": return "The message dated \(when)."
        case "record_date": return "The record dated \(when)."
        default: return "Atlas does not know when this version was made."
        }
    }

    static func listing(_ items: [String]) -> String {
        guard let last = items.last else { return "" }
        return items.count == 1 ? last : items.dropLast().joined(separator: ", ") + " and " + last
    }

    /// What code checked, one plain line each.
    public static func checks(_ why: [String: Any], index: Int) -> [String] {
        var out: [String] = []
        out.append((why["checked"] as? Bool) == true
            ? "Atlas checked by code that this passage is unchanged and exactly where the answer says."
            : "Atlas could not check this passage against its source again. Do not rely on it.")
        let supports = why["supports"] as? [[String: Any]] ?? []
        let mine = supports.first { ($0["citation"] as? Int) == index } ?? [:]
        let stated = (mine["figures"] as? [String] ?? []) + (mine["dates"] as? [String] ?? [])
        out.append(stated.isEmpty ? "It states none of the answer's figures or dates." : "It states \(listing(stated)) from the answer.")
        let sources = why["cited_sources"] as? Int ?? 1
        if supports.count > 1 { out.append("The answer cites \(supports.count) passages from \(sources) \(sources == 1 ? "source" : "sources").") }
        let unproven = (why["unproven_figures"] as? [Any] ?? []).count + (why["unproven_dates"] as? [Any] ?? []).count
        if unproven > 0 {
            out.append("Some figures or dates in the answer were not found in any cited passage.")
        } else if (why["verification"] as? String) == "verified" {
            out.append("Every figure and date in the answer was found in a cited passage.")
        }
        return out
    }

    /// Nil when the Core's answer is not a complete inspection: nothing half-understood is shown.
    public static func from(_ raw: [String: Any]) -> CitationInspection? {
        guard let text = raw["text"] as? String, let index = raw["citation_index"] as? Int, let evidence = raw["evidence"] as? [String: Any],
              let type = evidence["source_type"] as? String, let location = raw["location"] as? [String: Any], let version = raw["version"] as? [String: Any],
              let hash = version["version_sha256"] as? String, let why = raw["why"] as? [String: Any], let summary = why["summary"] as? String else { return nil }
        return CitationInspection(
            text: text, source: SourceNames.title(type), place: place(location), version: self.version(version),
            fingerprint: "Version " + String(hash.prefix(12)), checks: checks(why, index: index), summary: summary
        )
    }

    /// Fetch and explain one citation. A source no longer permitted, a source that changed and a Core that cannot be reached are each said plainly.
    public static func load(client: any CitationClient, taskID: String, index: Int) async -> LoadState<CitationInspection> {
        do {
            let raw = try await Task.detached(operation: { try client.citation(taskID, index: index) }).value
            guard let inspection = from(raw) else { return .unavailable(.unknownState) }
            return .loaded(inspection)
        } catch AtlasError.core(let code) {
            switch code {
            case "source_denied": return .denied("Atlas is no longer allowed to read this source, so the passage is not shown.")
            case "conflict": return .failed("This source has changed since the answer was written, so Atlas cannot show the passage it cited.")
            case "not_found": return .failed("This citation no longer exists.")
            default: return .failed(Catalogue.shared.error(code))
            }
        } catch {
            return .unavailable(.coreUnreachable)
        }
    }
}
