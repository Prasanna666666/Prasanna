import Foundation

/// The Settings line for what Atlas has read (S4-X05). Plain words for every state the Core reports, never the state's code, and when the disk is
/// nearly full it says so: nothing new is taken in, what is indexed is still searched, nothing is deleted, and it continues on its own.
public enum IndexStatusLine {
    public static let diskPressure = "Atlas has paused reading new items because this Mac is nearly out of space. What it has already read can still be searched, and nothing was deleted. Free some space and Atlas continues on its own."

    public static func text(_ status: [String: Any]) -> String {
        let indexed = status["indexed"] as? Int ?? 0
        let counts = (status["total"] as? Int).map { "Read \(indexed) of \($0)." } ?? "Read \(indexed)."
        if status["paused"] as? String == "disk_pressure" { return counts + " " + diskPressure }
        switch status["state"] as? String {
        case "idle": return counts + " Up to date."
        case "building", "rebuilding": return counts + " Still reading your sources."
        case "needs_attention": return counts + " Some items could not be read."
        default: return counts
        }
    }
}
