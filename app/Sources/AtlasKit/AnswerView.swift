import CryptoKit
import Foundation

public struct ConflictFigureView: Equatable {
    public let citation: Int
    public let value: String
    public let dated: String?
}

public struct CitationView: Identifiable {
    public let id: Int
    public let label: String
    public let quote: String?
    public let sourceVersionSHA256: String?
    let evidenceIdentity: Data?

    static func fingerprint(_ evidence: [String: Any]) -> Data? {
        guard let source = evidence["source_id"] as? String, !source.isEmpty,
              let type = evidence["source_type"] as? String, !type.isEmpty,
              let version = evidence["version_sha256"] as? String, version.count == 64,
              evidence["locator"] is [String: Any], evidence["span"] is [String: Any],
              JSONSerialization.isValidJSONObject(evidence),
              let encoded = try? JSONSerialization.data(withJSONObject: evidence, options: [.sortedKeys])
        else { return nil }
        return Data(SHA256.hash(data: encoded))
    }

    public func refersToSameEvidence(as other: CitationView) -> Bool {
        id == other.id && quote == other.quote && evidenceIdentity != nil && evidenceIdentity == other.evidenceIdentity
    }
}

/// What a screen prints for an answer: plain words from the catalogue, never a code, path or raw JSON.
public struct AnswerView {
    public let text: String, trust: String, modelLine: String, coverageLine: String?, notices: [String], notSearched: [String], citations: [CitationView]
    public let sourceCoverageLines: [String]
    public let languageLine: String?
    /// Sources that contributed citations or coverage (Core names): what a withdrawal of access must take it off the screen for (MAC-20).
    public let sourceTypes: Set<String>
    public let conflicts: [[ConflictFigureView]]
    public let conflictRemainders: [Int]

    public init(_ answer: [String: Any], catalogue c: Catalogue = .shared) {
        text = answer["answer"] as? String ?? ""
        let language = answer["language"] as? [String: Any]
        if let tag = language?["detected"] as? String, tag.count <= 30,
           tag.range(of: #"\A[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}\z"#, options: .regularExpression) != nil {
            let name = Locale.current.localizedString(forIdentifier: tag) ?? tag
            languageLine = "Estimated language: " + name
        } else {
            languageLine = nil
        }
        let verification = (answer["verification"] as? [String: Any])?["status"] as? String ?? "unverified"
        trust = c.verification[verification] ?? ""
        if let model = answer["model"] as? [String: Any], let id = model["model_id"] as? String {
            let role = model["role"] as? String ?? ""
            let label = c.modelLine.replacingOccurrences(of: "{model_id}", with: id).replacingOccurrences(of: "{role}", with: c.modelRoles[role] ?? role)
            let details = [
                "deep_model": "Atlas used the local research model.",
                "fallback_model": "Atlas used an approved local fallback because the first choice was unavailable.",
                "memory_fallback": "Atlas used an approved local fallback because the first choice did not fit in memory."
            ]
            modelLine = [label, details[model["route_reason"] as? String ?? ""]].compactMap { $0 }.joined(separator: " ")
        } else { modelLine = c.modelLineUnknown }
        if let coverage = answer["coverage"] as? [String: Any], let state = coverage["state"] as? String {
            let searched = coverage["searched"] as? Int ?? 0
            let line = (coverage["total"] as? Int).map { c.coverageLine.replacingOccurrences(of: "{searched}", with: "\(searched)").replacingOccurrences(of: "{total}", with: "\($0)") }
                ?? c.coverageLineUnknownTotal.replacingOccurrences(of: "{searched}", with: "\(searched)")
            coverageLine = searched == 0 && (coverage["total"] as? Int) == 0
                ? "No source coverage to report." : "\(c.coverageState[state] ?? "") \(line)"
        } else { coverageLine = nil }
        let sourceCoverage = (answer["coverage"] as? [String: Any])?["sources"] as? [[String: Any]] ?? []
        sourceCoverageLines = sourceCoverage.compactMap { row in
            guard let source = row["source_type"] as? String, let title = c.sourceKinds[source],
                  let state = row["state"] as? String, let label = ["complete": "Index complete", "partial": "Incomplete index", "indexing": "Still indexing"][state],
                  let searched = row["searched"] as? Int, searched >= 0 else { return nil }
            guard let total = row["total"] as? Int, total >= searched else { return "\(title): coverage unknown." }
            return "\(title): \(searched) of \(total) indexed. \(label)."
        }
        notices = (answer["limitations"] as? [String] ?? []).compactMap { c.limitations[$0] }
        notSearched = (answer["not_searched"] as? [[String: Any]] ?? []).map { n in
            let kind = c.sourceKinds[n["source_type"] as? String ?? ""] ?? "Another source"
            let reason = c.notSearchedReasons[n["reason_code"] as? String ?? ""] ?? "Atlas didn’t search this source."
            return "\(kind): \(reason)"
        }
        sourceTypes = Set((answer["citations"] as? [[String: Any]] ?? []).compactMap { ($0["evidence"] as? [String: Any])?["source_type"] as? String }).union(sourceCoverage.compactMap { $0["source_type"] as? String })
        citations = (answer["citations"] as? [[String: Any]] ?? []).enumerated().map { index, citation in
            let evidence = citation["evidence"] as? [String: Any] ?? [:]
            let locator = evidence["locator"] as? [String: Any] ?? [:]
            let kind = c.sourceKinds[evidence["source_type"] as? String ?? ""] ?? ""
            var template = c.locatorKinds[locator["kind"] as? String ?? ""] ?? c.locatorKinds["span_only"] ?? ""
            for (field, value) in locator where field != "kind" { template = template.replacingOccurrences(of: "{\(field)}", with: "\(value)") }
            if template.contains("{") { template = c.locatorKinds["span_only"] ?? "" }
            return CitationView(id: index, label: "\(kind), \(template)", quote: citation["quote"] as? String, sourceVersionSHA256: evidence["version_sha256"] as? String, evidenceIdentity: CitationView.fingerprint(evidence))
        }
        let citationCount = citations.count
        let currencies = Set(["EUR", "USD", "GBP", "JPY", "INR", "CHF"])
        let units = Set(["kg", "g", "lb", "km", "m", "cm", "kWh", "Wh", "MW", "mW", "kW", "%"])
        let groups: [([ConflictFigureView], Int)] = (answer["conflicts"] as? [[String: Any]] ?? []).compactMap { group in
            let currency = (group["currency"] as? String).flatMap { currencies.contains($0) ? $0 : nil }
            let unit = (group["unit"] as? String).flatMap { units.contains($0) ? $0 : nil }
            guard let figures = group["figures"] as? [[String: Any]] else { return nil }
            let rows = figures.compactMap { figure -> ConflictFigureView? in
                guard let citation = figure["citation"] as? Int, (0..<citationCount).contains(citation) else { return nil }
                let value: String
                if let exact = figure["exact_value"] as? String {
                    guard exact.range(of: #"^-?[0-9]{1,64}(\.[0-9]{1,32})?$"#, options: .regularExpression) != nil else { return nil }
                    value = exact
                } else if let legacy = figure["value"] as? NSNumber, legacy.doubleValue.isFinite {
                    value = legacy.stringValue
                } else { return nil }
                let counted = (currency ?? unit).map { "\(value) \($0)" } ?? value
                return ConflictFigureView(citation: citation, value: counted, dated: figure["dated"] as? String)
            }
            return rows.count >= 2 && rows.count == figures.count ? (rows, max(0, group["more_figures"] as? Int ?? 0)) : nil
        }
        conflicts = groups.map { $0.0 }
        conflictRemainders = groups.map { $0.1 }
    }
}

/// Accessibility focus can return only to the same citation, not to a reused row index after a source changes.
public struct CitationFocusAnchor {
    public enum Target: Hashable {
        case citation(turn: UUID, index: Int)
        case conflict(turn: UUID, group: Int, index: Int)
    }

    public let target: Target
    public let turn: UUID
    public let citation: CitationView

    public init(turn: UUID, citation: CitationView, conflict: (group: Int, index: Int)? = nil) {
        self.turn = turn
        self.citation = citation
        if let conflict { target = .conflict(turn: turn, group: conflict.group, index: conflict.index) }
        else { target = .citation(turn: turn, index: citation.id) }
    }

    public func survivingTarget(in answer: AnswerView?) -> Target? {
        guard let answer, let current = answer.citations.first(where: { $0.refersToSameEvidence(as: citation) }) else { return nil }
        switch target {
        case .citation: return target
        case .conflict(_, let group, let index):
            guard answer.conflicts.indices.contains(group), answer.conflicts[group].indices.contains(index),
                  answer.citations.indices.contains(answer.conflicts[group][index].citation),
                  answer.citations[answer.conflicts[group][index].citation].refersToSameEvidence(as: current) else { return nil }
            return target
        }
    }
}
