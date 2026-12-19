import CryptoKit
import Foundation

public struct PhotoTopicQuery: Sendable {
    private let tokens: Set<String>

    public init?(_ raw: String) {
        guard (1...70).contains(raw.count),
              !raw.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else { return nil }
        let words = Self.words(raw)
        guard (1...5).contains(words.count) else { return nil }
        tokens = words
    }

    public func matches(_ label: String) -> Bool { tokens.isSubset(of: Self.words(label)) }

    private static func words(_ text: String) -> Set<String> {
        Set(text.precomposedStringWithCompatibilityMapping.lowercased()
            .split(whereSeparator: { !$0.isLetter && !$0.isNumber }).map(String.init))
    }
}

/// Device-local derived tags. Authentication binds the opaque item and its precise version to every byte.
public enum PhotoTopicCacheEnvelope {
    public static let maximumBytes = 12_288

    private static func valid(_ labels: [String]) -> Bool {
        labels.count <= 5 && labels.allSatisfy {
            (1...80).contains($0.unicodeScalars.count) && !$0.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
        }
    }

    private static func binding(_ id: String, _ revision: String) -> Data? {
        guard id.range(of: #"\Ap[0-9a-f]{24}\z"#, options: .regularExpression) != nil,
              (1...256).contains(revision.utf8.count) else { return nil }
        return try? JSONEncoder().encode([id, revision])
    }

    public static func seal(_ labels: [String], key: SymmetricKey, id: String, revision: String) -> Data? {
        guard valid(labels), let aad = binding(id, revision), let bytes = try? JSONEncoder().encode(labels),
              let box = try? AES.GCM.seal(bytes, using: key, authenticating: aad),
              let combined = box.combined, combined.count <= maximumBytes else { return nil }
        return combined
    }

    public static func open(_ data: Data, key: SymmetricKey, id: String, revision: String) -> [String]? {
        guard data.count <= maximumBytes, let aad = binding(id, revision),
              let box = try? AES.GCM.SealedBox(combined: data),
              let bytes = try? AES.GCM.open(box, using: key, authenticating: aad),
              let labels = try? JSONDecoder().decode([String].self, from: bytes), valid(labels) else { return nil }
        return labels
    }
}
