import Foundation

public struct LocalGoalPreview: Decodable, Sendable {
    public struct Phase: Decodable, Sendable, Identifiable {
        public let sourceType: String
        public let state: String
        public let visibleCount: Int
        public var id: String { sourceType }

        public var note: String {
            switch state {
            case "results": return "\(visibleCount) matching indexed records"
            case "no_results": return "No indexed records matched"
            case "partial", "partial_no_results": return "Incomplete search · \(visibleCount) visible matches"
            case "denied": return "Not searched under current access"
            case "expired": return "Stopped at the time limit"
            case "cancelled", "skipped": return "Did not finish"
            default: return "Search could not be confirmed"
            }
        }
    }

    public struct Disagreement: Decodable, Sendable {
        public struct Figure: Decodable, Sendable {
            public let sourceType: String
            public let sourceId: String
            public let exactValue: String
            public let excerpt: String
            public let dated: String?
        }

        public let authority: String
        public let currency: String?
        public let unit: String?
        public let field: String?
        public let figures: [Figure]
    }

    public struct SourceReference: Decodable, Hashable, Sendable {
        public let sourceType: String
        public let sourceId: String
        public let excerpt: String?
    }

    public let category: String
    public let status: String
    public let steps: [String]
    public let sources: [Phase]
    public let conflicts: [Disagreement]?
    public let specialistChecks: SpecialistChecks?
    public let comparisonState: String?
    public let sourceRefs: [SourceReference]?

    public static func decode(_ raw: [String: Any], scoped: Set<String>) throws -> Self {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let result = try decoder.decode(Self.self, from: JSONSerialization.data(withJSONObject: raw))
        let names = Set(result.sources.map(\.sourceType))
        let refs = result.sourceRefs ?? []
        let referencePattern = #"\A[A-Za-z0-9._-]{1,120}\z"#
        guard result.sources.count == names.count, names == scoped, result.steps.count <= 4,
              result.sources.allSatisfy({ (0...20).contains($0.visibleCount) }),
              ["completed", "partially_completed", "failed", "cancelled", "expired"].contains(result.status),
              ["travel", "project", "ownership", "general"].contains(result.category),
              result.specialistChecks.map({ $0.isValid && $0.planned == scoped.count }) ?? true,
              result.comparisonState.map({ scoped.count >= 2 && ["checked", "partial", "not_enough_evidence", "unavailable"].contains($0) }) ?? true,
              !(["not_enough_evidence", "unavailable"].contains(result.comparisonState ?? "") && !(result.conflicts ?? []).isEmpty),
              refs.count <= 100, refs.count == Set(refs).count,
              refs.allSatisfy({ scoped.contains($0.sourceType) && $0.sourceId.range(of: referencePattern, options: .regularExpression) != nil
                  && ($0.excerpt.map { (1...400).contains($0.unicodeScalars.count) } ?? true) }),
              (result.conflicts?.count ?? 0) <= 20,
              (result.conflicts ?? []).allSatisfy({ validDisagreement($0, scoped: scoped) })
        else { throw AtlasError.core(code: "internal_error") }
        return result
    }

    public func withoutPrivateEvidence() -> Self {
        Self(category: category, status: status, steps: steps, sources: sources, conflicts: nil,
             specialistChecks: specialistChecks, comparisonState: comparisonState, sourceRefs: nil)
    }

    private static func validDisagreement(_ item: Disagreement, scoped: Set<String>) -> Bool {
        item.authority == "not_established" &&
        [item.currency, item.unit, item.field].compactMap { $0 }.count == 1 &&
        (item.field.map { ["due_date", "deadline", "departure_date", "arrival_date"].contains($0) } ?? true) &&
        (2...5).contains(item.figures.count) &&
        Set(item.figures.map(\.sourceType)).count >= 2 &&
        Set(item.figures.map(\.sourceId)).count == item.figures.count &&
        item.figures.allSatisfy { scoped.contains($0.sourceType) && (1...2_000).contains($0.excerpt.unicodeScalars.count) }
    }

}
