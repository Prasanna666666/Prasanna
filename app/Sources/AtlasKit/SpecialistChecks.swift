import Foundation

/// Counts from the coordinator, not confidence in facts, sources, or independent verification.
public struct SpecialistChecks: Decodable, Equatable, Sendable {
    public let planned: Int
    public let ran: Int
    public let checked: Int

    public var isValid: Bool {
        (0...5).contains(planned) && (0...planned).contains(ran) && (0...ran).contains(checked)
    }

    public var line: String {
        if ran == 0 { return "No specialist step was attempted." }
        if checked == 0 { return "No specialist output passed its checks." }
        return "\(checked) of \(planned) specialist outputs passed their checks. This doesn’t independently verify every fact."
    }

    public static func from(_ value: Any?) -> Self? {
        guard let value, JSONSerialization.isValidJSONObject(value),
              let data = try? JSONSerialization.data(withJSONObject: value),
              let decoded = try? JSONDecoder().decode(Self.self, from: data), decoded.isValid else { return nil }
        return decoded
    }
}
