import Foundation

public struct ConnectedWorkProjects: Decodable, Sendable {
    public struct Project: Decodable, Identifiable, Sendable {
        public let id: String
        public let title: String
        public let stage: String
        public let due: String?
        public let blocker: String
        public let deliverable: String
        public let dependsOn: [String]
        public let dependencyState: String

        public var dependencyNote: String? {
            switch dependencyState {
            case "none": return nil
            case "reported_done": return "Available prerequisites are reported complete."
            case "pending": return "At least one prerequisite is still open."
            case "not_reported": return "Some prerequisites weren’t included in this report."
            default: return "The reported prerequisites form a loop. Atlas won’t infer that this can start."
            }
        }
    }

    public let state: String
    public let projects: [Project]
    public let more: Bool

    public static func decode(_ payload: [String: Any]) throws -> Self {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let current = try decoder.decode(Self.self, from: JSONSerialization.data(withJSONObject: payload))
        guard ["available", "not_connected", "unavailable"].contains(current.state), current.projects.count <= 100,
              (current.state == "available" || (current.projects.isEmpty && !current.more)),
              Set(current.projects.map(\.id)).count == current.projects.count,
              current.projects.allSatisfy({
                  !$0.title.isEmpty && ["planned", "active", "blocked", "done"].contains($0.stage) &&
                  ["none", "pending", "not_reported", "reported_done", "conflict"].contains($0.dependencyState)
              })
        else { throw AtlasError.core(code: "internal_error") }
        return current
    }
}
