import XCTest
@testable import AtlasKit

final class RemoteOriginTests: XCTestCase {
    func testRemoteTransportKeepsSignedRequestsOnThePairedOrigin() throws {
        let transport = try XCTUnwrap(RemoteHTTP(address: "https://atlas.example.test:8443"))
        XCTAssertEqual(transport.boundTarget("/v1/tasks?limit=1")?.absoluteString,
                       "https://atlas.example.test:8443/v1/tasks?limit=1")
        XCTAssertNil(transport.boundTarget("https://unrelated.example.test/v1/tasks"))
        XCTAssertNil(transport.boundTarget("//unrelated.example.test/v1/tasks"))
        XCTAssertNil(transport.boundTarget("/v1/tasks#local"))
        XCTAssertNil(RemoteHTTP(address: "https://owner:secret@atlas.example.test"))
        XCTAssertNil(RemoteHTTP(address: "http://a-name.local"))
        XCTAssertNotNil(RemoteHTTP(address: "http://127.0.0.1:8765"))
    }
}
