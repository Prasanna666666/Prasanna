import Foundation

public struct NewsBriefing: Decodable, Sendable {
    public struct Source: Decodable, Sendable {
        public let url: URL
        public let publisher: String
        public let role: String
        public var displayRole: String {
            switch role {
            case "announcement": return "Announcement"
            case "availability": return "Availability"
            case "usage": return "Usage and pricing"
            default: return "Analysis"
            }
        }
        fileprivate var usable: Bool {
            url.scheme == "https" && url.host != nil && url.user == nil && url.password == nil
        }
    }

    public struct Story: Decodable, Sendable, Identifiable {
        public let id: String
        public let title: String
        public let published: String
        public let topic: String
        public let changed: String
        public let matters: String
        public let sources: [Source]
    }

    public let catalogueThrough: String
    public let stories: [Story]

    public static func decode(_ object: [String: Any]) throws -> Self {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let result = try decoder.decode(Self.self, from: JSONSerialization.data(withJSONObject: object))
        guard result.stories.allSatisfy({ !$0.sources.isEmpty && $0.sources.allSatisfy(\.usable) }) else {
            throw AtlasError.local("invalid news sources")
        }
        return result
    }
}
