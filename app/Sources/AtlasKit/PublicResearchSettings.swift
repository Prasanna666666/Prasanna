import Foundation

public struct PublicResearchSettings: Decodable, Equatable, Sendable {
    public let enabled: Bool
    public let template: String?
}
