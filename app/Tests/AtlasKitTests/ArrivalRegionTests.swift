import XCTest
@testable import AtlasKit

final class ArrivalRegionTests: XCTestCase {
    func testManualCircleIsBoundedAndDoesNotGuessCoordinates() {
        let valid = ArrivalRegion(latitude: "51,44", longitude: "5.48", radius: "300")
        XCTAssertEqual(valid?.latitude, 51.44)
        XCTAssertEqual(valid?.longitude, 5.48)
        XCTAssertEqual(valid?.radius, 300)
        XCTAssertNil(ArrivalRegion(latitude: "91", longitude: "0", radius: "300"))
        XCTAssertNil(ArrivalRegion(latitude: "0", longitude: "-181", radius: "300"))
        XCTAssertNil(ArrivalRegion(latitude: "NaN", longitude: "0", radius: "300"))
        XCTAssertNil(ArrivalRegion(latitude: "0", longitude: "0", radius: "149"))
        XCTAssertNil(ArrivalRegion(latitude: "0", longitude: "0", radius: "1501"))
    }
}
