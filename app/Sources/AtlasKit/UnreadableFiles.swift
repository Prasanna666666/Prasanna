import CryptoKit
import Foundation

public enum UnreadableCategory: String, CaseIterable, Sendable {
    case unsupported = "Unsupported format"
    case scanned = "Scanned pages"
    case retryable = "Can retry"
    case other = "Other reasons"

    static func classify(_ reason: String?) -> Self {
        switch reason {
        case "unsupported_format": return .unsupported
        case "ocr_required": return .scanned
        case "timeout", "extraction_failed": return .retryable
        default: return .other
        }
    }
}

public struct UnreadableFileRow: Identifiable, Sendable {
    public let id: String
    public let explanation: String
    public let category: UnreadableCategory
    public let sourceType: String
    public let identifiable: Bool
    public var retryable: Bool { identifiable && category == .retryable }
    public let canPreviewPageImage: Bool
    public let reviewPages: [Int]
    public let scanVersion: String?
}

public struct UnreadableFileList: Sendable {
    public let files: [UnreadableFileRow]
    public let truncated: Bool

    public struct Page: Sendable {
        public let source: String
        public let total: Int
        public let offset: Int
        public let next: String?
        public let previous: String?
    }

    public let page: Page?

    init?(_ response: [String: Any], page: Page? = nil) {
        guard let rows = response["files"] as? [[String: Any]], let truncated = response["truncated"] as? Bool else { return nil }
        var files: [UnreadableFileRow] = []
        var ids: Set<String> = []
        for row in rows {
            guard let id = row["file_id"] as? String, Self.validID(id), ids.insert(id).inserted,
                  let source = row["source_type"] as? String else { return nil }
            let explanation = UnreadableFiles.explanation(row)
            let isDocument = id.hasPrefix("d")
            let reason = row["reason_code"] as? String
            let canPreview = isDocument && source == "documents" && row["format"] as? String == "pdf" && reason == "ocr_required"
            let digest = row["scan_version"] as? String
            let scanVersion = canPreview && digest?.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil ? digest : nil
            files.append(UnreadableFileRow(
                id: id, explanation: explanation, category: isDocument ? UnreadableCategory.classify(reason) : .other,
                sourceType: source, identifiable: isDocument,
                canPreviewPageImage: canPreview,
                reviewPages: isDocument && source == "documents" ? (UnreadableFiles.reviewPages(row) ?? []) : [],
                scanVersion: scanVersion
            ))
        }
        self.files = files
        self.truncated = truncated
        self.page = page
    }

    private static let pageSize = 50
    fileprivate static let cursorPattern = #"\A(0|[1-9][0-9]{0,8}):[a-f0-9]{20}\z"#

    public static func paged(_ response: [String: Any], source: String, request: String?) -> Self? {
        let requestParts = request?.split(separator: ":")
        let requestedOffset = requestParts?.first.flatMap { Int(String($0)) } ?? 0
        guard response["source_type"] as? String == source,
              let rows = response["files"] as? [[String: Any]], rows.allSatisfy({ $0["source_type"] as? String == source }),
              let total = response["total"] as? Int, (0...999_999_999).contains(total),
              let offset = response["offset"] as? Int, offset >= 0, offset == requestedOffset, offset.isMultiple(of: pageSize),
              (offset == 0 || offset < total), rows.count == min(pageSize, total - offset),
              checkCursor(response["next"], expected: offset + pageSize < total ? offset + pageSize : nil, binding: requestParts?.last),
              checkCursor(response["previous"], expected: offset > 0 ? offset - pageSize : nil, binding: requestParts?.last)
        else { return nil }
        return Self(["files": rows, "truncated": false], page: Page(
            source: source, total: total, offset: offset, next: response["next"] as? String, previous: response["previous"] as? String
        ))
    }

    private static func checkCursor(_ value: Any?, expected: Int?, binding: Substring?) -> Bool {
        guard let expected else { return value is NSNull }
        guard let cursor = value as? String, cursor.range(of: cursorPattern, options: .regularExpression) != nil else { return false }
        let parts = cursor.split(separator: ":")
        return parts.first == Substring(String(expected)) && (binding == nil || parts.last == binding)
    }

    static func validID(_ value: String) -> Bool {
        value.utf8.count == 25 && value.range(of: "^[dm][0-9a-f]{24}$", options: .regularExpression) != nil
    }
}

/// The owner's list of files Atlas could not read (UC-L04/UC-L06), from the signed `GET /v1/index/unreadable` (an `UnreadableFiles`). The Core sends no file name
/// and no content, only a format and a reason code per file; this turns each into plain words and never shows a code. An unknown format or reason is said
/// generically, never guessed.
public enum UnreadableFiles {
    public static func formatWords(_ format: String?) -> String {
        switch format {
        case "message": return "A Mail message body"
        case "pdf": return "A PDF"
        case "docx": return "A Word document"
        case "odt": return "An OpenDocument text file"
        case "odp": return "An OpenDocument presentation"
        case "ods": return "An OpenDocument spreadsheet"
        case "pptx": return "A PowerPoint presentation"
        case "xlsx": return "An Excel workbook"
        case "csv": return "A CSV file"
        case "tsv": return "A tab-separated file"
        case "text": return "A text file"
        case "markdown": return "A Markdown note"
        default: return "A file"
        }
    }

    public static func reasonWords(_ reason: String?, format: String? = nil) -> String {
        switch reason {
        case "encrypted": return "is password-protected, so Atlas cannot open it. Remove the password if you want it searched."
        case "corrupt": return "looks damaged or is not what its name says, so Atlas did not read it."
        case "too_large", "limit_exceeded": return "is too large for Atlas to read in full, so none of it is searched."
        case "unsupported_format": return "is in a format Atlas cannot read yet. Identify it below, then save a readable PDF, Word, text or Markdown copy in an approved folder if you want it searched."
        case "timeout": return "took too long to read, so Atlas stopped and did not use it."
        case "unread_document_parts":
            if format == "pptx" || format == "odp" { return "was read only in part. Atlas searches supported slide text, not notes, hidden slides, charts or embedded content." }
            if format == "xlsx" || format == "ods" { return "was read only in part. Atlas searches supported cell values, not formulas, hidden rows or sheets, or unsupported formatting." }
            return "contains parts Atlas didn’t read, such as headers, notes or embedded content. Only readable body text is searched."
        case "ocr_required": return "has pages Atlas couldn’t read in full. Atlas searches any readable text on those pages, but not the unread parts. Check them against the original or use a fully searchable copy."
        default: return "could not be read."
        }
    }

    static func explanation(_ row: [String: Any]) -> String {
        let format = row["format"] as? String
        let base = "\(formatWords(format)) \(reasonWords(row["reason_code"] as? String, format: format))"
        if format == "message" { return base + " Attachments are not inspected." }
        guard let pages = reviewPages(row), let total = row["review_page_count"] as? Int else { return base }
        let shown = pages.map(String.init).joined(separator: ", ")
        let others = total == pages.count ? "." : " and \(total - pages.count) more."
        return base + " Pages to check: " + shown + others
    }

    static func reviewPages(_ row: [String: Any]) -> [Int]? {
        guard row["format"] as? String == "pdf", row["reason_code"] as? String == "ocr_required",
              let pages = row["pages_needing_review"] as? [Int], !pages.isEmpty, pages.count <= 50,
              pages.allSatisfy({ (1...2000).contains($0) }), pages == Array(Set(pages)).sorted(),
              let total = row["review_page_count"] as? Int, (pages.count...2000).contains(total) else { return nil }
        return pages
    }

    /// One plain sentence per file, newest first as the Core sent them, then a line when the list is longer than what was sent.
    public static func lines(_ listing: [String: Any]) -> [String] {
        let files = listing["files"] as? [[String: Any]] ?? []
        var out = files.map(explanation)
        if out.isEmpty { out.append("No unreadable files have been reported. Check indexing status for coverage.") }
        if listing["truncated"] as? Bool == true { out.append("More files could not be read than are shown here.") }
        return out
    }
}


public struct IndexedPDFScanInput: Sendable {
    public struct DraftLine: Decodable, Sendable {
        public let text: String
        public let confidence: Float
        public let region: [Double]

        var valid: Bool {
            guard (1...1200).contains(text.unicodeScalars.count), !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  !text.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains),
                  (0...1).contains(confidence), region.count == 4, region.allSatisfy({ (0...1).contains($0) }) else { return false }
            return region[2] > 0 && region[3] > 0 && region[0] + region[2] <= 1.001 && region[1] + region[3] <= 1.001
        }
    }

    private struct Reply: Decodable {
        let fileID: String
        let sha256: String
        let page: Int
        let pdfBytes: String
        let automaticDraft: [DraftLine]?
        let reviewed: Bool?

        enum CodingKeys: String, CodingKey {
            case sha256, page, reviewed
            case fileID = "file_id"
            case pdfBytes = "pdf_bytes"
            case automaticDraft = "automatic_draft"
        }
    }

    public let data: Data
    public let draft: [DraftLine]
    public let reviewed: Bool

    static func parse(_ raw: [String: Any], file: UnreadableFileRow, page: Int) throws -> Self {
        guard let reply = try? JSONDecoder().decode(Reply.self, from: JSONSerialization.data(withJSONObject: raw)),
              reply.fileID == file.id, reply.page == page, let version = file.scanVersion, reply.sha256 == version,
              reply.pdfBytes.utf8.count <= 2_666_668,
              let bytes = Data(base64Encoded: reply.pdfBytes), (1...2_000_000).contains(bytes.count),
              SHA256.hash(data: bytes).map({ String(format: "%02x", $0) }).joined() == version else {
            throw AtlasError.core(code: "internal_error")
        }
        let draft = reply.automaticDraft ?? []
        guard draft.count <= 256, draft.allSatisfy(\.valid) else { throw AtlasError.core(code: "internal_error") }
        return Self(data: bytes, draft: draft, reviewed: reply.reviewed == true && !draft.isEmpty)
    }
}
