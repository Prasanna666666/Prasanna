import CoreText
import ImageIO
import UniformTypeIdentifiers
import XCTest
@testable import AtlasMacClient

/// CHAT-03: Apple's real recognition on a made-up picture. Synthetic data only.
final class PhotoLookTests: XCTestCase {
    private func picture(_ labels: [(String, CGPoint)]) throws -> Data {
        let context = try XCTUnwrap(CGContext(data: nil, width: 2400, height: 1200, bitsPerComponent: 8, bytesPerRow: 0,
                                              space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue))
        context.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1)); context.fill(CGRect(x: 0, y: 0, width: 2400, height: 1200))
        let font = CTFontCreateWithName("Helvetica" as CFString, 60, nil)
        for (text, point) in labels {
            let line = CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: [NSAttributedString.Key(kCTFontAttributeName as String): font]))
            context.textPosition = point; CTLineDraw(line, context)
        }
        let out = NSMutableData()
        let target = try XCTUnwrap(CGImageDestinationCreateWithData(out, UTType.png.identifier as CFString, 1, nil))
        CGImageDestinationAddImage(target, try XCTUnwrap(context.makeImage()), nil)
        XCTAssertTrue(CGImageDestinationFinalize(target))
        return out as Data
    }

    func testWordsOfOneLabelStayTogetherAndApartFromTheNext() throws {
        let seen = try XCTUnwrap(PhotoLook.look(try picture([("Oat drink", CGPoint(x: 150, y: 900)), ("No milk", CGPoint(x: 150, y: 820)),
                                                             ("Butter biscuits", CGPoint(x: 1700, y: 300)), ("Contains milk", CGPoint(x: 1700, y: 220))])))
        let lines = seen.split(separator: "\n").map(String.init)
        XCTAssertTrue(lines.contains { $0.contains("top left") && $0.contains("Oat drink") && $0.contains("No milk") && !$0.contains("biscuits") }, seen)
        XCTAssertTrue(lines.contains { $0.contains("bottom right") && $0.contains("Butter biscuits") && $0.contains("Contains milk") }, seen)
    }

    func testAFileThatIsNoPictureGivesNothing() { XCTAssertNil(PhotoLook.look(Data("no picture".utf8))) }

    func testTheQuestionCarriesTheWordsAndNeverThePicture() throws {
        let encoder = JSONEncoder(); encoder.keyEncodingStrategy = .convertToSnakeCase
        let with = String(decoding: try encoder.encode(TaskRequest(objective: "What is this?", sourceScope: ["documents"], photo: "Shows: dog.")), as: UTF8.self)
        XCTAssertTrue(with.contains("\"photo\":\"Shows: dog.\""))
        let without = String(decoding: try encoder.encode(TaskRequest(objective: "Hello", sourceScope: ["documents"])), as: UTF8.self)
        XCTAssertFalse(without.contains("photo"))
    }
}
