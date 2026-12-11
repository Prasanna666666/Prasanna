import Foundation

public struct UnreadableFileRow: Identifiable, Sendable {
    public let id: String
    public let explanation: String
}

public struct UnreadableFileList: Sendable {
    public let files: [UnreadableFileRow]
    public let truncated: Bool

    init?(_ response: [String: Any]) {
        guard let rows = response["files"] as? [[String: Any]], let truncated = response["truncated"] as? Bool else { return nil }
        var files: [UnreadableFileRow] = []
        var ids: Set<String> = []
        for row in rows {
            guard let id = row["file_id"] as? String, Self.validID(id), ids.insert(id).inserted else { return nil }
            let explanation = "\(UnreadableFiles.formatWords(row["format"] as? String)) \(UnreadableFiles.reasonWords(row["reason_code"] as? String))"
            files.append(UnreadableFileRow(id: id, explanation: explanation))
        }
        self.files = files
        self.truncated = truncated
    }

    static func validID(_ value: String) -> Bool {
        value.utf8.count == 25 && value.range(of: "^d[0-9a-f]{24}$", options: .regularExpression) != nil
    }
}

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
        if out.isEmpty { out.append("No unreadable files have been reported. Check indexing status for coverage.") }
        if listing["truncated"] as? Bool == true { out.append("More files could not be read than are shown here.") }
        return out
    }
}
