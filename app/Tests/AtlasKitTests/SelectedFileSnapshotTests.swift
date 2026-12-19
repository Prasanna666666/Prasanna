import Darwin
import Foundation
import XCTest
@testable import AtlasKit

final class SelectedFileSnapshotTests: XCTestCase {
    func testReadsTheWholeSelectedFileOnlyWithinItsDeclaredLimit() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = folder.appendingPathComponent("source.json")
        let bytes = Data("abcdefgh".utf8)
        try bytes.write(to: file)
        XCTAssertEqual(try SelectedFileSnapshot.read(file, maxBytes: 8), bytes)
        XCTAssertThrowsError(try SelectedFileSnapshot.read(file, maxBytes: 7))
        try Data().write(to: file)
        XCTAssertThrowsError(try SelectedFileSnapshot.read(file, maxBytes: 8))
        let remote = try XCTUnwrap(URL(string: "https://example.invalid/synthetic.json"))
        XCTAssertThrowsError(try SelectedFileSnapshot.read(remote, maxBytes: 8))
    }

    func testRefusesLinksAndNonregularPathsWithoutWaitingForAWriter() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        let target = folder.appendingPathComponent("original.txt")
        let link = folder.appendingPathComponent("shortcut.txt")
        let pipe = folder.appendingPathComponent("pipe")
        try Data("selected".utf8).write(to: target)
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: target)
        #if os(macOS)
        XCTAssertEqual(Darwin.mkfifo(pipe.path, 0o600), 0)
        XCTAssertThrowsError(try SelectedFileSnapshot.read(pipe, maxBytes: 16))
        #endif
        XCTAssertThrowsError(try SelectedFileSnapshot.read(link, maxBytes: 16))
        XCTAssertThrowsError(try SelectedFileSnapshot.read(folder, maxBytes: 16))
        XCTAssertEqual(try String(contentsOf: target, encoding: .utf8), "selected")
    }

    func testVersionRejectsReplacementWithIdenticalBytes() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = folder.appendingPathComponent("source.txt")
        let bytes = Data("exact evidence".utf8)
        try bytes.write(to: file)
        let before = try SelectedFileSnapshot.readVersioned(file, maxBytes: 32)
        XCTAssertEqual(before.data, bytes)
        XCTAssertTrue(SelectedFileSnapshot.isCurrent(before.version, at: file))
        try FileManager.default.moveItem(at: file, to: folder.appendingPathComponent("old.txt"))
        try bytes.write(to: file)
        XCTAssertEqual(try SelectedFileSnapshot.read(file, maxBytes: 32), bytes)
        XCTAssertFalse(SelectedFileSnapshot.isCurrent(before.version, at: file))
    }
}
