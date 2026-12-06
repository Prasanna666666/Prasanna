import Foundation

/// A signed Core calculation result. Numeric text stays in the exact wire form.
public enum Calculation: Equatable, Sendable {
    case exact(String)
    case fraction(String, approximate: String)

    public init?(_ payload: [String: Any]) {
        guard payload["kind"] as? String == "arithmetic",
              let value = payload["value"] as? String, !value.isEmpty,
              let exact = payload["exact"] as? Bool else { return nil }
        if exact {
            guard payload["approximate"] is NSNull else { return nil }
            self = .exact(value)
        } else {
            guard let approximate = payload["approximate"] as? String, !approximate.isEmpty else { return nil }
            self = .fraction(value, approximate: approximate)
        }
    }
}

extension CoreClient {
    public func calculate(_ expression: String) throws -> Calculation {
        guard let result = Calculation(try compute(kind: "arithmetic", args: [expression])) else {
            throw AtlasError.local("Atlas could not read this calculation result.")
        }
        return result
    }
}
