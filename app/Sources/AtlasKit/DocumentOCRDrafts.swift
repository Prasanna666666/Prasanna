import Foundation
import CryptoKit

public struct DocumentOCRDraft: Decodable, Equatable, Identifiable, Sendable {
    public let fileID: String
    public let page: Int
    public let scanVersion: String
    public let excerpt: String
    public let reviewed: Bool?
    public var id: String { fileID + ":" + String(page) }

    enum CodingKeys: String, CodingKey {
        case page, excerpt, reviewed
        case fileID = "file_id"
        case scanVersion = "scan_version"
    }

    var valid: Bool {
        fileID.range(of: #"\Ad[a-f0-9]{24}\z"#, options: .regularExpression) != nil
            && scanVersion.range(of: #"\A[a-f0-9]{64}\z"#, options: .regularExpression) != nil
            && (1...2000).contains(page) && (1...360).contains(excerpt.unicodeScalars.count)
    }

    public var scanTarget: UnreadableFileRow {
        UnreadableFileRow(id: fileID, explanation: "Scan draft", category: .scanned, sourceType: "documents",
                          identifiable: true, canPreviewPageImage: true, reviewPages: [page], scanVersion: scanVersion)
    }

    public static func digest(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    public static func accepts(_ value: String) -> Bool {
        (1...2000).contains(value.unicodeScalars.count)
            && !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    static func parse(_ raw: [String: Any]) throws -> [Self] {
        struct Wire: Decodable { let drafts: [DocumentOCRDraft] }
        let decoded = try JSONDecoder().decode(Wire.self, from: JSONSerialization.data(withJSONObject: raw))
        guard decoded.drafts.count <= 12, decoded.drafts.allSatisfy(\.valid),
              Set(decoded.drafts.map(\.id)).count == decoded.drafts.count else { throw AtlasError.core(code: "internal_error") }
        return decoded.drafts
    }
}
