import Foundation

public struct HomeDeviceReport: Sendable {
    public struct Device: Equatable, Identifiable, Sendable {
        public let id: String
        public let version: String
        public let mode: String
        public let target: Int
        public let observedAt: Date
        public let canChange: Bool

        public func payload(target: Int, now: Date) -> [String: Any]? {
            guard canChange, mode == "heating", (50...350).contains(target), target != self.target,
                  (0...300).contains(now.timeIntervalSince(observedAt)) else { return nil }
            return ["id": id, "version": version, "target_tenths_c": target, "expected_tenths_c": self.target]
        }
    }

    public let devices: [Device]
    public let state: String

    public static func parse(_ data: [String: Any]) throws -> HomeDeviceReport {
        guard let state = data["state"] as? String, ["not_connected", "unavailable", "available"].contains(state),
              let raw = data["devices"] as? [[String: Any]], raw.count <= 24,
              state == "available" || raw.isEmpty else { throw AtlasError.core(code: "internal_error") }
        let parser = ISO8601DateFormatter()
        var seen = Set<String>()
        let devices = try raw.map { row -> Device in
            guard let id = row["id"] as? String, id.range(of: #"^[A-Za-z0-9_-]{1,40}$"#, options: .regularExpression) != nil,
                  seen.insert(id).inserted, let version = row["version"] as? String,
                  version.range(of: #"^[A-Za-z0-9._-]{1,80}$"#, options: .regularExpression) != nil,
                  let mode = row["mode"] as? String, ["heating", "off", "unknown"].contains(mode),
                  let target = row["target_tenths_c"] as? Int, (50...350).contains(target),
                  let rawStamp = row["observed_at"] as? String, let stamp = parser.date(from: rawStamp),
                  let allowed = row["can_change"] as? Bool, !allowed || mode == "heating"
            else { throw AtlasError.core(code: "internal_error") }
            return Device(id: id, version: version, mode: mode, target: target, observedAt: stamp, canChange: allowed)
        }
        return HomeDeviceReport(devices: devices, state: state)
    }
}
