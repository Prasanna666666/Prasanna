import Foundation

/// What the owner is told when Atlas refused one of their own changes (an add, edit or remove of their records). The Core says why with a
/// content-free code when its store refused before writing anything; the app turns that code into what to do, and keeps the plain fallback for
/// any other outcome.
public enum ActionRefusal {
    static let reasons: [String: String] = [
        "reversible_changes_off": "New reversible changes are off in Atlas Settings. Nothing was changed.",
        "ambiguous_time": "Atlas needs the time zone of that time, so it lands at the right moment. Nothing was saved.",
        "bad_date": "Enter a real calendar date as YYYY-MM-DD. Nothing was saved.",
        "bad_time": "Atlas could not read that time. Nothing was saved.",
        "bad_time_range": "The end is before the start. Nothing was saved.",
        "dependency_cycle": "Choose a prerequisite that does not lead back to this project.",
        "dependency_missing": "That prerequisite is no longer available. Choose another or clear it.",
        "dependency_open": "Finish the prerequisite before marking this project done.",
        "conflict": "This changed since you opened it. Reload it and try again.",
        "connector_revoked": "This service is disconnected. Reconnect it in Connections before trying again.",
        "idempotency_conflict": "Atlas already received a different request for this change. Review the current records before trying again.",
        "undo_conflict": "The record or connection changed. Atlas did not undo it.",
        "exists": "That is already saved.",
        "not_found": "That no longer exists.",
        "invalid": "Some of that could not be saved as written. Nothing was saved.",
    ]

    public static func message(_ outcome: [String: Any], fallback: String) -> String {
        let status = outcome["status"] as? String
        let code = outcome["code"] as? String
        if status == "failed" || status == "refused" {
            switch code {
            case "outcome_unknown", "undo_outcome_unknown", "undo_failed":
                return "Atlas couldn’t confirm what changed. Check the current state before trying again."
            case "approval_state_unavailable":
                return "Atlas couldn’t record the approval. Check Activity before trying again."
            case "action_state_unavailable":
                return "Atlas couldn’t confirm its action history and paused new changes. Check Activity after restarting Atlas."
            default: break
            }
        }
        guard status == "refused", let code, let reason = reasons[code] else { return fallback }
        return reason
    }
}
