import Foundation
import XCTest
@testable import AtlasKit

final class LegacyCatalogueSetTests: XCTestCase {
    let code = String(repeating: "a", count: 64)

    private func data(authenticated: Bool? = nil, position: Int? = nil, duplicate: Bool = false) throws -> Data {
        var row: [String: Any] = [
            "format": "atlas-legacy-catalogue-set-v1",
            "migration_performed": false,
            "original_files_included": false,
            "access_restored": false,
            "review_sha256": code,
            "catalogues": [
                ["position": 1, "legacy_kind": "finance", "database_bytes": 64,
                 "source_key_preserved": true, "database_sha256": code],
                ["position": 2, "legacy_kind": "library", "database_bytes": 128,
                 "source_key_preserved": false, "database_sha256": duplicate ? code : String(repeating: "b", count: 64)]
            ]
        ]
        if let authenticated { row["authenticated"] = authenticated }
        if let position { row["selected_position"] = position }
        return try JSONSerialization.data(withJSONObject: row)
    }

    func testPreviewCannotMasqueradeAsAuthenticatedRecovery() throws {
        let preview = try data()
        XCTAssertEqual(LegacyCatalogueSet.parse(status: 0, data: preview, selected: 2)?.catalogues.count, 2)
        XCTAssertNil(LegacyCatalogueSet.parse(status: 0, data: preview, reviewed: code))
        XCTAssertNil(LegacyCatalogueSet.parse(status: 0, data: try data(duplicate: true), selected: 2))
    }

    func testRecoveryBindsReviewAndExactMember() throws {
        let report = try data(authenticated: true, position: 2)
        XCTAssertNotNil(LegacyCatalogueSet.parse(status: 0, data: report, reviewed: code, position: 2))
        XCTAssertNil(LegacyCatalogueSet.parse(status: 0, data: report, reviewed: code, position: 1))
        XCTAssertNil(LegacyCatalogueSet.parse(status: 0, data: report, reviewed: code))
        XCTAssertNil(LegacyCatalogueSet.parse(status: 0, data: report, reviewed: String(repeating: "c", count: 64), position: 2))
    }
}
