import AtlasKit
import XCTest

final class PickedDomainEvidenceTests: XCTestCase {
    func testOnlyTheSelectedDomainAndExactReviewedFileCanBeShown() throws {
        let digest = String(repeating: "a", count: 64)
        let data = Data("""
        {
          "status":"verified_quotes","domain":"finance","original_sha256":"\(digest)",
          "file_quotes":["425.00 EUR"],"domain_citations":[{"quote":"412.30 EUR","evidence":{
             "source_id":"record-1234","source_type":"finance","version_sha256":"\(digest)"}}]
        }
        """.utf8)
        let result = try JSONDecoder().decode(PickedDomainEvidence.self, from: data)
        XCTAssertTrue(result.matches(domain: .finance, digest: digest, preview: "Rent is 425.00 EUR."))
        XCTAssertFalse(result.matches(domain: .health, digest: digest, preview: "Rent is 425.00 EUR."))
        XCTAssertFalse(result.matches(domain: .finance, digest: "different", preview: "Rent is 425.00 EUR."))
        XCTAssertFalse(result.matches(domain: .finance, digest: digest, preview: "Rent is 425.00 euro."))

        let otherSource = Data(String(decoding: data, as: UTF8.self)
            .replacingOccurrences(of: #""source_type":"finance""#, with: #""source_type":"health""#).utf8)
        let mismatched = try JSONDecoder().decode(PickedDomainEvidence.self, from: otherSource)
        XCTAssertFalse(mismatched.matches(domain: .finance, digest: digest, preview: "Rent is 425.00 EUR."))
    }

    func testProviderReceiptMatchesTheReviewedMessageNotAnUnseenVersion() throws {
        let digest = String(repeating: "b", count: 64)
        let data = Data("""
        {
          "status":"verified_quotes","domain":"health","original_sha256":"\(digest)",
          "mail_quotes":["61 bpm"],"domain_citations":[{"quote":"64 bpm","evidence":{
             "source_id":"record-5678","source_type":"health","version_sha256":"\(digest)"}}]
        }
        """.utf8)
        let result = try JSONDecoder().decode(ProviderDomainEvidence.self, from: data)
        XCTAssertTrue(result.matches(domain: .health, digest: digest, preview: "Reading: 61 bpm"))
        XCTAssertFalse(result.matches(domain: .health, digest: "changed", preview: "Reading: 61 bpm"))
        XCTAssertFalse(result.matches(domain: .health, digest: digest, preview: "Reading: 62 bpm"))
        XCTAssertFalse(result.matches(domain: .finance, digest: digest, preview: "Reading: 61 bpm"))
    }
}
