import Foundation
import XCTest
@testable import AtlasKit

final class EmergencyPacketTests: XCTestCase {
    func testReadsPythonReaderFixture() throws {
        let wire = "QVRMQVMtRU1FUkdFTkNZLTEKAAECAwQFBgcICQoLAm+zaaKArHj0Yf7lwp0KGOCi7lueCFU/WQuJpX4IZnGoMN2J37F96gCKdWkETzmm7n4ghHjYPqw9HU0="
        let key = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="
        let packet = try XCTUnwrap(Data(base64Encoded: wire))
        XCTAssertEqual(try EmergencyPacket.open(packet, code: key), "Emergency instructions\nCall café support.\n")
    }

    func testOnlyExactNoteOpensWithItsOwnCode() throws {
        let text = "Private instructions: phone number\nSecond line"
        let first = try EmergencyPacket.seal(text)
        let second = try EmergencyPacket.seal(text)
        XCTAssertNotEqual(first.code, second.code)
        XCTAssertNotEqual(first.packet, second.packet)
        XCTAssertNil(first.packet.range(of: Data(text.utf8)))
        XCTAssertEqual(try EmergencyPacket.open(first.packet, code: first.code), text)
        XCTAssertThrowsError(try EmergencyPacket.open(first.packet, code: second.code))
        XCTAssertThrowsError(try EmergencyPacket.open(first.packet + Data([1]), code: first.code))
        var damaged = first.packet
        damaged[damaged.index(before: damaged.endIndex)] ^= 1
        XCTAssertThrowsError(try EmergencyPacket.open(damaged, code: first.code))
    }

    func testRejectsEmptyOversizedAndNonDisplayableNotes() {
        for text in ["  \n", String(repeating: "é", count: EmergencyPacket.maxTextBytes), "\u{1B}[2J", "position\u{202E}"] {
            XCTAssertThrowsError(try EmergencyPacket.seal(text))
        }
    }
}
