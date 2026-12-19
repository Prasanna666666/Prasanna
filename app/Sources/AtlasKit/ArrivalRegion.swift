import Foundation

/// A manually chosen circle. The app does not fetch the phone's current coordinates.
public struct ArrivalRegion: Equatable, Sendable {
    public let latitude: Double
    public let longitude: Double
    public let radius: Double

    public init?(latitude: String, longitude: String, radius: String) {
        guard let latitude = Self.coordinate(latitude), (-90...90).contains(latitude),
              let longitude = Self.coordinate(longitude), (-180...180).contains(longitude),
              let radius = Int(radius.trimmingCharacters(in: .whitespacesAndNewlines)), (150...1500).contains(radius) else { return nil }
        self.latitude = latitude
        self.longitude = longitude
        self.radius = Double(radius)
    }

    private static func coordinate(_ raw: String) -> Double? {
        let cleaned = raw.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: ",", with: ".")
        guard cleaned.range(of: #"^-?[0-9]{1,3}(\.[0-9]{1,7})?$"#, options: .regularExpression) != nil else { return nil }
        return Double(cleaned)
    }
}
