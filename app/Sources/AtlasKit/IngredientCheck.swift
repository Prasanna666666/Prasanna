import Foundation

public struct IngredientCheck: Decodable, Sendable {
    public enum State: String, Decodable, Sendable {
        case reviewMatches = "review_matches"
        case noSupportedMatch = "no_supported_match"
    }

    public enum Preference: String, CaseIterable, Decodable, Hashable, Sendable {
        case eggs, fish, meat, mushrooms, dairy

        public var title: String {
            switch self {
            case .eggs: return "Eggs"
            case .fish: return "Fish"
            case .meat: return "Meat"
            case .mushrooms: return "Mushrooms"
            case .dairy: return "Dairy"
            }
        }
    }

    public struct Match: Decodable, Sendable {
        public let category: Preference
        public let terms: [String]
    }

    public let state: State
    public let matches: [Match]
    public let suitabilityConfirmed: Bool

    enum CodingKeys: String, CodingKey {
        case state, matches, suitabilityConfirmed = "suitability_confirmed"
    }
}
