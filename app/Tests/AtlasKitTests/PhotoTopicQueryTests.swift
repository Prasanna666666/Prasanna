import CryptoKit
import XCTest
@testable import AtlasKit

final class PhotoTopicQueryTests: XCTestCase {
    func testVisualTopicMatchingUsesWholeWordsOnly() throws {
        let beach = try XCTUnwrap(PhotoTopicQuery("  SEA  beach "))
        XCTAssertTrue(beach.matches("beach, sea"))
        XCTAssertFalse(beach.matches("seabird on a beach"))
        XCTAssertFalse(beach.matches("beach at sunset"))
        XCTAssertNil(PhotoTopicQuery("line\nbreak"))
    }
}

final class PhotoTopicCacheEnvelopeTests: XCTestCase {
    func testTopicsRequireTheExactItemVersionAndLocalKey() throws {
        let local = SymmetricKey(size: .bits256)
        let other = SymmetricKey(size: .bits256)
        let picked = "p000000000000000000000001"
        let differentPhoto = "p000000000000000000000002"
        let blob = try XCTUnwrap(PhotoTopicCacheEnvelope.seal(["synthetic beach"], key: local, id: picked, revision: "vision-1|revision-5"))
        XCTAssertNil(String(data: blob, encoding: .utf8)?.range(of: "synthetic beach"))
        XCTAssertEqual(PhotoTopicCacheEnvelope.open(blob, key: local, id: picked, revision: "vision-1|revision-5"), ["synthetic beach"])
        XCTAssertNil(PhotoTopicCacheEnvelope.open(blob, key: local, id: differentPhoto, revision: "vision-1|revision-5"))
        XCTAssertNil(PhotoTopicCacheEnvelope.open(blob, key: local, id: picked, revision: "vision-1|revision-6"))
        XCTAssertNil(PhotoTopicCacheEnvelope.open(blob, key: other, id: picked, revision: "vision-1|revision-5"))
        var damaged = blob
        damaged[damaged.startIndex] ^= 0xff
        XCTAssertNil(PhotoTopicCacheEnvelope.open(damaged, key: local, id: picked, revision: "vision-1|revision-5"))
        XCTAssertNil(PhotoTopicCacheEnvelope.seal(["private\nraw"], key: local, id: picked, revision: "revision-5"))
    }
}
