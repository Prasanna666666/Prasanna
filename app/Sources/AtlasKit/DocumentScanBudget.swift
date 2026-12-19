import CoreFoundation
import Foundation

/// A current owner-only setting for scanning the designated Documents folder.
public struct DocumentScanBudget: Equatable, Sendable {
    public let limit: Int
    public let minimum: Int
    public let maximum: Int
    public let directoryMaximum: Int
    public let refreshPending: Bool

    public init?(_ raw: [String: Any], requested: Int? = nil) {
        guard raw["source_type"] as? String == "documents",
              let limit = Self.integer(raw["limit"]), let minimum = Self.integer(raw["minimum"]),
              let maximum = Self.integer(raw["maximum"]), let directoryMaximum = Self.integer(raw["directory_maximum"]),
              minimum >= 1, minimum <= limit, limit <= maximum, maximum <= 20_000,
              (1...50_000).contains(directoryMaximum), requested == nil || requested == limit,
              let pending = raw["refresh_pending"] as? NSNumber, CFGetTypeID(pending) == CFBooleanGetTypeID()
        else { return nil }
        self.limit = limit
        self.minimum = minimum
        self.maximum = maximum
        self.directoryMaximum = directoryMaximum
        self.refreshPending = pending.boolValue
    }

    private static func integer(_ value: Any?) -> Int? {
        guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
        let count = number.intValue
        return number.doubleValue == Double(count) ? count : nil
    }
}
