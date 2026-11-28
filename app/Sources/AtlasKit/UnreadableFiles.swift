import Foundation

/// The owner's list of files Atlas could not read (UC-L04/UC-L06), from the signed `GET /v1/index/unreadable` (an `UnreadableFiles`). The Core sends no file name
/// and no content, only a format and a reason code per file; this turns each into plain words and never shows a code. An unknown format or reason is said
/// generically, never guessed.
public enum UnreadableFiles {
    public static func formatWords(_ format: String?) -> String {
        switch format {
        case "pdf": return "A PDF"
        case "docx": return "A Word document"
        case "text": return "A text file"
        case "markdown": return "A Markdown note"
        default: return "A file"
        }
    }

    public static func reasonWords(_ reason: String?) -> String {
        switch reason {
        case "encrypted": return "is password-protected, so Atlas cannot open it. Remove the password if you want it searched."
        case "corrupt": return "looks damaged or is not what its name says, so Atlas did not read it."
        case "too_large", "limit_exceeded": return "is too large for Atlas to read in full, so none of it is searched."
        case "unsupported_format": return "is in a format Atlas cannot read yet."
        case "timeout": return "took too long to read, so Atlas stopped and did not use it."
        default: return "could not be read."
        }
    }

    /// One plain sentence per file, newest first as the Core sent them, then a line when the list is longer than what was sent.
    public static func lines(_ listing: [String: Any]) -> [String] {
        let files = listing["files"] as? [[String: Any]] ?? []
        var out = files.map { "\(formatWords($0["format"] as? String)) \(reasonWords($0["reason_code"] as? String))" }
        if out.isEmpty { out.append("Atlas could read every file it was given.") }
        if listing["truncated"] as? Bool == true { out.append("More files could not be read than are shown here.") }
        return out
    }
}
