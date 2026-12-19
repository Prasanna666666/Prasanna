import Foundation

public struct GitHubIssueReport: Decodable, Equatable, Sendable {
    public struct Row: Decodable, Equatable, Identifiable, Sendable {
        public let number: Int
        public let title: String
        public let titleShortened: Bool
        public let state: String
        public let updatedAt: String
        public var id: Int { number }
    }

    public let state: String
    public let repository: String?
    public let issues: [Row]
    public let more: Bool

    public static func decode(_ raw: [String: Any]) throws -> Self {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let result = try decoder.decode(Self.self, from: JSONSerialization.data(withJSONObject: raw))
        guard ["available", "not_connected", "unavailable"].contains(result.state),
              result.issues.count <= 30, Set(result.issues.map(\.number)).count == result.issues.count
        else { throw AtlasError.core(code: "internal_error") }
        if result.state == "available" {
            guard let repo = result.repository,
                  repo.range(of: #"\A[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\z"#, options: .regularExpression) != nil,
                  !repo.hasSuffix("/."), !repo.hasSuffix("/.."), result.issues.allSatisfy({
                      $0.number > 0 && $0.number <= Int(Int32.max)
                        && !$0.title.isEmpty && $0.title.unicodeScalars.count <= 160
                        && !$0.title.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
                        && ["open", "closed"].contains($0.state)
                        && ISO8601DateFormatter().date(from: $0.updatedAt) != nil
                  })
            else { throw AtlasError.core(code: "internal_error") }
        } else if result.repository != nil || !result.issues.isEmpty || result.more {
            throw AtlasError.core(code: "internal_error")
        }
        return result
    }
}
