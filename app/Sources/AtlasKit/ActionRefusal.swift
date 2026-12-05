import Foundation

/// What the owner is told when Atlas refused one of their own changes (an add, edit or remove of their records). The Core says why with a
/// content-free code when its store refused before writing anything; the app turns that code into what to do, and keeps the plain fallback for
/// any other outcome.
public enum ActionRefusal {
    static let reasons: [String: String] = [
        "ambiguous_time": "Atlas needs the time zone of that time, so it lands at the right moment. Nothing was saved.",
        "bad_time": "Atlas could not read that time. Nothing was saved.",
        "bad_time_range": "The end is before the start. Nothing was saved.",
        "conflict": "This changed since you opened it. Reload it and try again.",
        "exists": "That is already saved.",
        "not_found": "That no longer exists.",
        "invalid": "Some of that could not be saved as written. Nothing was saved.",
    ]

    public static func message(_ outcome: [String: Any], fallback: String) -> String {
        guard outcome["status"] as? String == "refused", let code = outcome["code"] as? String, let reason = reasons[code] else { return fallback }
        return reason
    }
}
