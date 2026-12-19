import Foundation

public struct SpaceSavedWork: Decodable, Equatable, Identifiable, Sendable {
    public let itemId: String
    public let kind: String
    public let available: Bool
    public let reference: String?
    public let title: String?
    public let version: Int?
    public let citationIndex: Int?
    public let expectedVersion: String?
    public var id: String { itemId }

    var valid: Bool {
        guard id.range(of: #"\Asp-[a-f0-9]{32}\z"#, options: .regularExpression) != nil,
              ["record", "answer"].contains(kind) else { return false }
        if !available { return reference == nil && title == nil && version == nil && citationIndex == nil && expectedVersion == nil }
        guard let reference, let title, !title.isEmpty, title.unicodeScalars.count <= 160,
              reference.range(of: #"\A[A-Za-z0-9._-]{1,120}\z"#, options: .regularExpression) != nil else { return false }
        return kind == "record" ? (version ?? 0) > 0 && citationIndex == nil && expectedVersion == nil
            : version == nil && (0...9999).contains(citationIndex ?? -1)
                && expectedVersion?.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil
    }

    public static func decode(_ raw: [String: Any]) throws -> Self {
        let value: Self = try SpaceWorkContext.decodeJSON(raw)
        guard value.valid else { throw AtlasError.core(code: "internal_error") }
        return value
    }
}

public struct SpaceWorkContext: Decodable, Equatable, Sendable {
    public struct Discovery: Decodable, Equatable, Sendable {
        public struct Entry: Decodable, Equatable, Identifiable, Sendable {
            public let reference: String
            public let title: String
            public let date: String
            public let reason: String
            public let version: Int
            public var id: String { reference }
            public var note: String {
                switch reason {
                case "overdue_project": return "Past the recorded deadline"
                case "recorded_project_deadline": return "Recorded project deadline"
                default: return "Recorded trip start"
                }
            }
        }
        public let items: [Entry]
        public let more: Bool
    }

    public let space: String
    public let items: [SpaceSavedWork]
    public let discovery: Discovery

    static func decodeJSON<T: Decodable>(_ raw: [String: Any]) throws -> T {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return try decoder.decode(T.self, from: JSONSerialization.data(withJSONObject: raw))
    }

    public static func decode(_ raw: [String: Any], space: ContextSpace) throws -> Self {
        let result: Self = try decodeJSON(raw)
        guard result.space == space.rawValue, result.items.count <= 64,
              Set(result.items.map(\.id)).count == result.items.count, result.items.allSatisfy(\.valid),
              result.discovery.items.count <= 4, Set(result.discovery.items.map(\.id)).count == result.discovery.items.count,
              result.discovery.items.allSatisfy({ entry in
                  entry.version > 0 && !entry.title.isEmpty && entry.title.unicodeScalars.count <= 160
                    && entry.reference.range(of: #"\A[A-Za-z0-9._-]{1,120}\z"#, options: .regularExpression) != nil
                    && entry.date.range(of: #"\A[0-9]{4}-[0-9]{2}-[0-9]{2}\z"#, options: .regularExpression) != nil
                    && ["overdue_project", "recorded_project_deadline", "recorded_trip_start"].contains(entry.reason)
              }) else { throw AtlasError.core(code: "internal_error") }
        return result
    }
}

public struct SpaceRecordSnippet: Decodable, Equatable, Sendable {
    public let space: String
    public let reference: String
    public let version: Int
    public let title: String
    public let fields: [String: String]

    public static func decode(_ raw: [String: Any], space: ContextSpace, reference: String, version: Int) throws -> Self {
        let value: Self = try SpaceWorkContext.decodeJSON(raw)
        let allowed: Set<String> = space == .travel ? ["starts", "ends", "booking", "journey_status"] : ["status", "due_on", "deliverable", "blocker"]
        guard value.space == space.rawValue, value.reference == reference, value.version == version, !value.title.isEmpty,
              Set(value.fields.keys).isSubset(of: allowed), value.fields.values.allSatisfy({ $0.unicodeScalars.count <= 160 })
        else { throw AtlasError.core(code: "internal_error") }
        return value
    }
}
