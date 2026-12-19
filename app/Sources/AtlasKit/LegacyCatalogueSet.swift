import Foundation

public struct LegacyCatalogueSet: Decodable, Equatable, Sendable {
    public struct Member: Decodable, Equatable, Identifiable, Sendable {
        public let position: Int
        public let kind: LegacyInventory.Kind
        public let databaseBytes: Int64
        public let keyPreserved: Bool
        fileprivate let databaseDigest: String
        public var id: Int { position }

        enum CodingKeys: String, CodingKey {
            case position, kind = "legacy_kind", databaseBytes = "database_bytes"
            case keyPreserved = "source_key_preserved", databaseDigest = "database_sha256"
        }
    }

    public struct MigrationRoute: Decodable, Equatable, Identifiable, Sendable {
        public enum Route: String, Decodable, Sendable {
            case finance = "finance_reconciliation"
            case trip = "exact_trip_checklists"
            case originals = "encrypted_custody_and_checked_original_recovery"
            case custody = "locked_to_encrypted_custody"
        }

        public let position: Int
        public let route: Route
        public let mappedRows: Int?
        public let sourceOnlyRows: Int?
        public let compatibleChecklists: Int?
        public let sourceOnlyChecklists: Int?
        public let coverage: String?
        public let mappingReconciled: Bool?
        public let caseCoverage: String?
        public let verifiedCaseReferences: Int?
        public let sourceOnlyCaseRows: Int?
        public let uniquelyMatchedPhotoRows: Int?
        public let sourceOnlyPhotoRows: Int?
        public var id: Int { position }

        enum CodingKeys: String, CodingKey {
            case position, route, coverage
            case mappedRows = "mapped_rows", sourceOnlyRows = "source_only_rows"
            case compatibleChecklists = "compatible_checklists", sourceOnlyChecklists = "source_only_checklists"
            case mappingReconciled = "mapping_reconciled"
            case caseCoverage = "case_coverage", verifiedCaseReferences = "verified_case_references", sourceOnlyCaseRows = "source_only_case_rows"
            case uniquelyMatchedPhotoRows = "uniquely_matched_photo_rows", sourceOnlyPhotoRows = "source_only_item_rows"
        }

        public var description: String {
            switch route {
            case .finance:
                guard mappingReconciled == true, let mappedRows, let sourceOnlyRows else {
                    return "Automatic Finance import didn’t reconcile. Preserve this export without importing it."
                }
                return "\(mappedRows) Finance rows can be imported after review. \(sourceOnlyRows) rows stay archived."
            case .trip:
                let trips: String
                if coverage == "complete", let compatibleChecklists, let sourceOnlyChecklists, compatibleChecklists >= 0, sourceOnlyChecklists >= 0 {
                    trips = "\(compatibleChecklists) checklists can match an exact trip. \(sourceOnlyChecklists) stay archived."
                } else { trips = "Checklist mapping isn’t confirmed." }
                guard caseCoverage == "complete", let verifiedCaseReferences, let sourceOnlyCaseRows,
                      verifiedCaseReferences >= 0, sourceOnlyCaseRows >= 0 else { return trips }
                return trips + " \(verifiedCaseReferences) case references can be copied to Projects; \(sourceOnlyCaseRows) stay archived."
            case .originals:
                guard coverage == "complete", let uniquelyMatchedPhotoRows, let sourceOnlyPhotoRows,
                      uniquelyMatchedPhotoRows >= 0, sourceOnlyPhotoRows >= 0 else {
                    return "Photo mapping isn’t confirmed. Preserve the exact old catalogue."
                }
                return "\(uniquelyMatchedPhotoRows) photo rows have a unique recorded fingerprint. \(sourceOnlyPhotoRows) entries stay archived. Matching original files must still be selected and checked."
            case .custody:
                return "Preserve the catalogue without importing its records."
            }
        }
    }

    public static let range = 2...6
    public let catalogues: [Member]
    public let review: String
    public let migrationRoutes: [MigrationRoute]?
    private let format: String
    private let migrationPerformed: Bool
    private let originalFilesIncluded: Bool
    private let accessRestored: Bool
    private let authenticated: Bool?
    private let selectedPosition: Int?
    private let recoveredAll: Bool?

    enum CodingKeys: String, CodingKey {
        case format, catalogues, authenticated, selectedPosition = "selected_position", recoveredAll = "recovered_all"
        case review = "review_sha256", migrationPerformed = "migration_performed"
        case originalFilesIncluded = "original_files_included", accessRestored = "access_restored"
        case migrationRoutes = "migration_routes"
    }

    public static func acceptsDigest(_ text: String) -> Bool {
        text.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil
    }

    public static func parse(status: Int32, data: Data, selected: Int? = nil, reviewed: String? = nil, position: Int? = nil, allRecovered: Bool = false) -> Self? {
        guard status == 0, data.count <= 64_000, let value = try? JSONDecoder().decode(Self.self, from: data),
              value.format == "atlas-legacy-catalogue-set-v1", !value.migrationPerformed,
              !value.originalFilesIncluded, !value.accessRestored,
              acceptsDigest(value.review), range.contains(value.catalogues.count),
              selected.map({ $0 == value.catalogues.count }) ?? true,
              reviewed.map({ acceptsDigest($0) && $0 == value.review }) ?? true,
              (value.authenticated == true) == (reviewed != nil), value.selectedPosition == position,
              (value.recoveredAll == true) == allRecovered, !allRecovered || (position == nil && reviewed != nil),
              position.map({ (1...value.catalogues.count).contains($0) }) ?? true,
              Set(value.catalogues.map(\.databaseDigest)).count == value.catalogues.count,
              value.migrationRoutes.map({ $0.map(\.position) == value.catalogues.map(\.position) }) ?? true,
              value.catalogues.enumerated().allSatisfy({ entry in
                  entry.element.position == entry.offset + 1 && acceptsDigest(entry.element.databaseDigest)
                  && (1...8_589_934_592).contains(entry.element.databaseBytes)
              }) else { return nil }
        return value
    }
}
