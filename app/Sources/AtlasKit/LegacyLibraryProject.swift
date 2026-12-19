import Foundation

/// A verified reference to a Library case; not the case summary or a claim that its actual files were restored.
public struct LegacyLibraryProject: Decodable, Equatable, Sendable {
    public let caseID: Int
    public let digest: String
    public let catalogueMembers: Int

    private enum CodingKeys: String, CodingKey {
        case caseID = "case_id"
        case digest = "database_sha256"
        case catalogueMembers = "catalogue_members"
    }

    public static func parse(status: Int32, data: Data, id: Int, digest: String) -> Self? {
        guard status == 0, data.count <= 512,
              let value = try? JSONDecoder().decode(Self.self, from: data),
              value.caseID == id, id > 0, value.digest == digest, LegacyCatalogueSet.acceptsDigest(value.digest),
              (1...100).contains(value.catalogueMembers) else { return nil }
        return value
    }

    public var recordID: String { "legacy-case-\(digest)-\(caseID)" }

    public func draft(title: String) -> RecordDraft? {
        let title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...120).contains(title.unicodeScalars.count), title.utf8.count <= 480,
              title.unicodeScalars.allSatisfy({ !CharacterSet.controlCharacters.contains($0) }) else { return nil }
        var result = RecordDraft(domain: .projects)
        result.title = title
        result.reference = "Legacy Library case \(caseID); \(catalogueMembers) catalogue references. Files not restored."
        return result
    }
}
