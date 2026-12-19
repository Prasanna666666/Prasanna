import CryptoKit
import Foundation

/// A disconnected, read-only snapshot of owner-entered instructions. Never takes an Atlas client or account key.
public enum EmergencyPacket {
    public enum Failure: Error { case invalid }

    private static let header = Data("ATLAS-EMERGENCY-1\n".utf8)
    public static let maxTextBytes = 16_384
    public static let maxPacketBytes = maxTextBytes + header.count + 28

    public static func accepts(_ instructions: String) -> Bool {
        !instructions.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            instructions.utf8.count <= maxTextBytes &&
            instructions.unicodeScalars.allSatisfy {
                ($0.properties.generalCategory != .control && $0.properties.generalCategory != .format) ||
                    $0 == "\n" || $0 == "\r" || $0 == "\t"
            }
    }

    public static func seal(_ instructions: String) throws -> (packet: Data, code: String) {
        guard accepts(instructions) else { throw Failure.invalid }
        let key = SymmetricKey(size: .bits256)
        let box = try AES.GCM.seal(Data(instructions.utf8), using: key, authenticating: header)
        guard let combined = box.combined else { throw Failure.invalid }
        return (header + combined, key.withUnsafeBytes { Data($0).base64EncodedString() })
    }

    public static func open(_ packet: Data, code: String) throws -> String {
        guard packet.count <= maxPacketBytes, packet.starts(with: header),
              code.utf8.count == 44, let bytes = Data(base64Encoded: code), bytes.count == 32,
              bytes.base64EncodedString() == code else { throw Failure.invalid }
        let sealed = try AES.GCM.SealedBox(combined: Data(packet.dropFirst(header.count)))
        let clear = try AES.GCM.open(sealed, using: SymmetricKey(data: bytes), authenticating: header)
        guard let instructions = String(data: clear, encoding: .utf8), accepts(instructions) else { throw Failure.invalid }
        return instructions
    }
}
