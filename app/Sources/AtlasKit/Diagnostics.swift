import Foundation

public struct DiagnosticRow: Identifiable, Sendable {
    public let id: String
    public let title: String
    public let state: String
    public let detail: String

    public static func rows(_ response: [String: Any]) throws -> [DiagnosticRow] {
        guard let checks = response["checks"] as? [[String: String]] else { throw AtlasError.core(code: "internal_error") }
        let states = ["ok": "Ready", "degraded": "Needs attention", "failed": "Unavailable"]
        let reasons = ["corrupt": "The source permission store could not be verified.", "index_paused": "Indexing is paused.",
                       "partial_coverage": "There are items Atlas hasn’t indexed yet.", "unreadable_items": "Some items could not be read.",
                       "incomplete": "The scan isn’t finished.", "disk_low": "Disk space is low.", "disk_critical": "Disk space is critically low."]
        return try checks.map { check in
            guard let name = check["name"], let status = check["status"], let state = states[status] else { throw AtlasError.core(code: "internal_error") }
            let title = name == "designation_store" ? "Source permissions" : name == "disk" ? "Disk space" : SourceNames.title(String(name.dropFirst(6))) + " index"
            let detail = reasons[check["code"] ?? ""] ?? (status == "ok" ? "" : "No further details.")
            return DiagnosticRow(id: name, title: title, state: state, detail: detail)
        }
    }
}
