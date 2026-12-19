import Foundation

public struct PhoneHandoff: Identifiable, Equatable, Sendable {
    public let id: String
    public let question: String
    public let expiresAt: Date
    public let phase: TaskPhase

    public static func list(_ response: [String: Any]) throws -> [Self] {
        guard let rows = response["handoffs"] as? [[String: String]], rows.count <= 20 else {
            throw AtlasError.core(code: "internal_error")
        }
        let entries: [Self] = try rows.map { row in
            guard let id = row["task_id"], let question = row["question"], let date = SourceAccessHistory.date(row["expires_at"]),
                  let state = row["state"] else { throw AtlasError.core(code: "internal_error") }
            let phase = TaskPhase.from(coreState: state)
            guard phase != .unknown else { throw AtlasError.core(code: "internal_error") }
            return Self(id: id, question: question, expiresAt: date, phase: phase)
        }
        guard Set(entries.map(\.id)).count == entries.count else { throw AtlasError.core(code: "internal_error") }
        return entries
    }
}
