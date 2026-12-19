import AtlasKit
import CryptoKit
import Darwin
import Foundation

private struct Fixture: Decodable {
    let file: String
    let language: String
    let expected: String
    let sha256: String
}

private struct Counts: Encodable {
    var cases = 0
    var exact = 0
    var unsupported = 0
    var unconfirmed = 0
}

private struct Report: Encodable {
    let fixture_sha256: String
    let by_language: [String: Counts]
}

private enum InvalidFixture: Error { case shape, digest }

private func hash(_ bytes: Data) -> String {
    SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
}

private func readBounded(_ file: URL, max: Int) throws -> Data {
    let properties = try file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
    guard properties.isRegularFile == true, properties.isSymbolicLink == false,
          let size = properties.fileSize, (1...max).contains(size) else { throw InvalidFixture.shape }
    let handle = try FileHandle(forReadingFrom: file)
    defer { try? handle.close() }
    guard let bytes = try handle.read(upToCount: max + 1), (1...max).contains(bytes.count) else { throw InvalidFixture.shape }
    return bytes
}

private func normalized(_ text: String) -> String {
    text.precomposedStringWithCanonicalMapping.split(whereSeparator: \.isWhitespace).joined(separator: " ")
}

private func evaluate(_ fixture: Fixture, folder: URL) throws -> Counts {
    guard fixture.file.range(of: #"\A[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}\.(png|jpg|heic)\z"#, options: .regularExpression) != nil,
          fixture.language.range(of: #"\A[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,3}\z"#, options: .regularExpression) != nil,
          !normalized(fixture.expected).isEmpty, fixture.expected.unicodeScalars.count <= 2_000 else { throw InvalidFixture.shape }
    let file = folder.appendingPathComponent(fixture.file, isDirectory: false)
    let input = try readBounded(file, max: IngredientPhoto.maxBytes)
    guard hash(input) == fixture.sha256 else { throw InvalidFixture.digest }
    do {
        let scan = try IngredientPhoto.scanFixture(input, language: fixture.language)
        return Counts(cases: 1, exact: normalized(scan.text) == normalized(fixture.expected) && scan.reviewLineNumbers.isEmpty ? 1 : 0)
    } catch IngredientPhoto.Failure.languageUnsupported {
        return Counts(cases: 1, unsupported: 1)
    } catch {
        return Counts(cases: 1, unconfirmed: 1)
    }
}

private func run() throws -> Report {
    guard CommandLine.arguments.count == 2 else { throw InvalidFixture.shape }
    let manifest = URL(fileURLWithPath: CommandLine.arguments[1]).standardizedFileURL
    let input = try readBounded(manifest, max: 256_000)
    let fixtures = try JSONDecoder().decode([Fixture].self, from: input)
    guard (1...128).contains(fixtures.count),
          Set(fixtures.map(\.file)).count == fixtures.count else { throw InvalidFixture.shape }
    var counts: [String: Counts] = [:]
    for fixture in fixtures {
        let outcome = try evaluate(fixture, folder: manifest.deletingLastPathComponent())
        var total = counts[fixture.language.lowercased(), default: Counts()]
        total.cases += outcome.cases
        total.exact += outcome.exact
        total.unsupported += outcome.unsupported
        total.unconfirmed += outcome.unconfirmed
        counts[fixture.language.lowercased()] = total
    }
    return Report(fixture_sha256: hash(input), by_language: counts)
}

do {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    let output = try encoder.encode(run())
    print(String(decoding: output, as: UTF8.self))
} catch {
    FileHandle.standardError.write(Data("OCR fixture measurement refused. Check the manifest, images and digests.\n".utf8))
    exit(1)
}
