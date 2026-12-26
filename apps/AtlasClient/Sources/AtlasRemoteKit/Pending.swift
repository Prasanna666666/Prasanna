import Foundation

/// The little a client keeps between launches: an unconfirmed question, an unconfirmed approved action and the ids of its own tasks. No answers, no sources.
public struct ClientState: Codable, Equatable {
    public var pendingQuestion: Data?
    public var approvedAction: ApprovedAction?
    public var ownTasks: [OwnTask] = []
    public init() {}

    public struct OwnTask: Codable, Equatable, Identifiable {
        public let id: String
        public let question: String
        public init(id: String, question: String) { self.id = id; self.question = question }
    }

    public mutating func remember(_ task: OwnTask) {
        ownTasks.removeAll { $0.id == task.id }
        ownTasks.insert(task, at: 0)
        if ownTasks.count > 100 { ownTasks.removeLast(ownTasks.count - 100) }
    }
}

public struct ClientStateFile {
    private let url: URL
    public init(url: URL? = nil) {
        let folder = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("AtlasClient", isDirectory: true)
        self.url = url ?? folder.appendingPathComponent("state.json")
    }
    public func load() -> ClientState {
        (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode(ClientState.self, from: $0) } ?? ClientState()
    }
    /// Written before anything is sent: if this fails, the caller must not send.
    public func save(_ state: ClientState) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        #if os(iOS)
        try JSONEncoder().encode(state).write(to: url, options: [.atomic, .completeFileProtection])
        #else
        try JSONEncoder().encode(state).write(to: url, options: .atomic)
        #endif
    }
    public func erase() { try? FileManager.default.removeItem(at: url) }
}
